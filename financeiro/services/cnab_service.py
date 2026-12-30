"""
Servico CNAB - Geracao de Remessa e Processamento de Retorno

Integra com boleto_cnab_api para geracao de arquivos CNAB 240/400.

API boleto_cnab_api: https://github.com/Maxwbh/boleto_cnab_api
Docker: docker run -p 9292:9292 maxwbh/boleto_cnab_api

Endpoints utilizados:
- POST /api/remessa  - Gerar arquivo CNAB remessa (240/400)
- POST /api/retorno  - Processar arquivo CNAB retorno

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
Empresa: M&S do Brasil LTDA
"""
import io
import json
import re
import time
import logging
import requests
import base64
from decimal import Decimal
from datetime import datetime
from typing import Dict, List

from django.conf import settings
from django.utils import timezone
from django.db import transaction
from django.core.files.base import ContentFile

logger = logging.getLogger(__name__)

# Status HTTP tratados como TRANSIENTES na geração de remessa: não são erro
# definitivo, e sim sintoma de que o serviço BRCobrança ainda está acordando
# (cold start do Render free responde 429; reinícios respondem 502/503/504).
# São re-tentados com backoff longo antes de virar erro ao usuário.
STATUS_TRANSIENTES = frozenset({429, 502, 503, 504})


# Mapeamento de bancos para o BRCobranca
# Fonte única: financeiro.services.bancos.BANCOS_SUPORTADOS
from .bancos import BANCOS_SUPORTADOS as _BANCOS
BANCOS_BRCOBRANCA = {cod: spec['brcobranca_id'] for cod, spec in _BANCOS.items()}

# Provedores que NÃO usam arquivo CNAB de remessa (cobrança registrada via
# Boleto-API gateway; conciliação por evento push/webhook). Contas com esses
# providers são excluídas de toda elegibilidade de remessa CNAB.
PROVIDERS_BOLETO_API = ('c6', 'sicoob')

# Codigos de ocorrencia padrao CNAB
OCORRENCIAS_CNAB = {
    '01': ('ENTRADA', 'Entrada Confirmada'),
    '02': ('ENTRADA', 'Entrada Confirmada'),
    '03': ('REJEICAO', 'Entrada Rejeitada'),
    '06': ('LIQUIDACAO', 'Liquidacao Normal'),
    '09': ('BAIXA', 'Baixa'),
    '10': ('BAIXA', 'Baixa por Solicitacao'),
    '11': ('BAIXA', 'Baixa por Protesto'),
    '14': ('BAIXA', 'Baixa por Devolucao'),
    '17': ('LIQUIDACAO', 'Liquidacao apos Baixa'),
    '19': ('TARIFA', 'Confirmacao de Instrucao de Protesto'),
    '23': ('PROTESTO', 'Entrada em Cartorio'),
    '25': ('PROTESTO', 'Protestado e Baixado'),
    '27': ('TARIFA', 'Tarifa'),
}


# Decisão 5 (UX 2): banco informado no cabeçalho do arquivo de retorno.
# Posições (1-based) do código do banco no registro header, as mesmas que o
# BRCobrança usa para escolher a classe do banco (Retorno::Cnab400::Base e
# Retorno::Cnab240::Base, `codigo_banco_do_arquivo`; Brcobranca.detectar_banco):
#   CNAB 400 → posições 77 a 79; CNAB 240 → posições 1 a 3.
# Códigos que o BRCobrança trata como o mesmo banco (Santander: 033 e 353).
BANCOS_EQUIVALENTES_RETORNO = {'353': '033'}


def codigo_banco_do_cabecalho(primeira_linha: str, layout: str) -> str | None:
    """Código do banco no header do retorno, ou None se não for identificável."""
    linha = primeira_linha or ''
    codigo = linha[0:3] if layout == 'CNAB_240' else linha[76:79]
    # '000' não é código de banco (campo zerado): trata como não identificado.
    if not re.fullmatch(r'\d{3}', codigo or '') or codigo == '000':
        return None
    return codigo


def _mesmo_banco(cod_a: str, cod_b: str) -> bool:
    def norm(c):
        c = (c or '').strip()
        return BANCOS_EQUIVALENTES_RETORNO.get(c, c)
    return norm(cod_a) == norm(cod_b)


def mensagem_banco_divergente(codigo_arquivo: str, codigo_conta: str) -> str:
    from . import bancos as _bancos

    def rotulo(c):
        nome = _bancos.nome(c)
        return f'{c} — {nome}' if nome and nome != c else (c or '(vazio)')
    return (f'Este arquivo é do banco {rotulo(codigo_arquivo)}, mas a conta selecionada é do banco '
            f'{rotulo(codigo_conta)}. Nenhum registro foi processado.')


MSG_BANCO_NAO_IDENTIFICADO = (
    'Não foi possível identificar o banco no cabeçalho do arquivo. '
    'Confira se o arquivo é mesmo da conta selecionada.'
)


class CNABService:
    """
    Servico para geracao de arquivos de remessa e processamento de retorno.
    Integra com a API boleto_cnab_api (Docker container).

    Endpoints:
    - POST /api/remessa - Gerar arquivo CNAB remessa
    - POST /api/retorno - Processar arquivo CNAB retorno
    """

    def __init__(self):
        # URL do servico boleto_cnab_api (container Docker)
        # https://github.com/Maxwbh/boleto_cnab_api
        self.brcobranca_url = getattr(
            settings,
            'BRCOBRANCA_URL',
            'http://localhost:9292'
        )
        # Timeout de leitura das chamadas de remessa: piso de 60s porque a 1ª
        # chamada logo após o wake do Render free pode demorar dezenas de segundos.
        self.timeout = max(getattr(settings, 'BRCOBRANCA_TIMEOUT', 60), 60)
        self.max_tentativas = getattr(settings, 'BRCOBRANCA_MAX_TENTATIVAS', 3)
        self.delay_inicial = getattr(settings, 'BRCOBRANCA_DELAY_INICIAL', 2)
        # Espera máxima por tentativa ao tratar 429 (respeitando Retry-After do
        # servidor sem travar a requisição síncrona da contadora).
        self.delay_max_429 = getattr(settings, 'BRCOBRANCA_DELAY_MAX_429', 8)
        # Warm-up do serviço antes do lote: GET /api/health com timeout folgado.
        self.health_timeout = getattr(settings, 'BRCOBRANCA_HEALTH_TIMEOUT', 90)
        # Backoff longo (s) para status transientes/cold start. A soma cobre a
        # janela de wake do Render free (~30s) antes de desistir.
        self.backoff_transiente = list(
            getattr(settings, 'BRCOBRANCA_BACKOFF_COLD_START', [5, 10, 20, 30])
        )
        # Marcador de warm-up: garante uma única chamada ao /api/health por
        # instância (= 1x por lote, pois gerar_remessas_por_escopo reusa a mesma
        # instância para todas as contas).
        self._servico_acordado = False

    def _get_banco_brcobranca(self, codigo_banco: str) -> str | None:
        """Identificador do banco no motor, ou None se o motor não atende o banco.

        Antes caía em 'banco_brasil' para banco desconhecido — a remessa saía no
        layout do BB para outro banco.
        """
        return BANCOS_BRCOBRANCA.get(codigo_banco)

    def _warm_up(self) -> bool:
        """
        Acorda o serviço BRCobrança antes do lote (GET /api/health).

        No Render free, após ~15 min ocioso a API dorme; o 1º acesso leva
        ~20-30s para acordar e, nessa janela, responde 429. Uma única chamada
        ao health acorda o serviço para o lote inteiro — evitando 429 conta a
        conta. Idempotente por instância (1x por lote).

        Best-effort: se o health não responder a tempo, NÃO aborta — o backoff
        longo das chamadas de remessa (STATUS_TRANSIENTES) ainda cobre a janela
        de wake e só então exibe a mensagem amigável ao usuário.

        Returns:
            True se o serviço respondeu (já acordado); False caso contrário.
        """
        if self._servico_acordado:
            return True
        url = f'{self.brcobranca_url}/api/health'
        _t0 = time.monotonic()
        try:
            resp = requests.get(url, timeout=self.health_timeout)
            # 200 = health OK; 404/405 indicam serviço no ar (rota/método difere)
            if resp.status_code in (200, 404, 405):
                self._servico_acordado = True
                logger.info(
                    '[Remessa] warm-up BRCobrança OK em %.1fs (HTTP %d) — serviço acordado',
                    time.monotonic() - _t0, resp.status_code,
                )
                return True
            logger.warning(
                '[Remessa] warm-up BRCobrança respondeu HTTP %d (ainda acordando?) — '
                'prosseguindo com backoff longo nas chamadas de remessa',
                resp.status_code,
            )
        except requests.exceptions.RequestException as e:
            logger.warning(
                '[Remessa] warm-up BRCobrança falhou (%s) — prosseguindo com backoff '
                'longo nas chamadas de remessa', e,
            )
        return False

    def _formatar_cpf_cnpj(self, documento: str) -> str:
        """Remove formatacao do CPF/CNPJ"""
        if documento:
            return documento.replace('.', '').replace('-', '').replace('/', '')
        return ''

    def _formatar_data(self, data) -> str:
        """
        Formata data para o padrao BRCobranca (YYYY/MM/DD).
        Aceita date, datetime (naive ou aware). Para datetime aware, converte
        para hora local antes de extrair a data (evita problema de fuso UTC-3).
        """
        if data is None:
            return ''
        if hasattr(data, 'tzinfo') and data.tzinfo is not None:
            # datetime timezone-aware: converter para local antes de .date()
            from django.utils import timezone as _tz
            data = _tz.localtime(data).date()
        elif hasattr(data, 'date') and callable(data.date):
            # datetime naive: extrair date
            data = data.date()
        # agora é um objeto date
        return data.strftime('%Y/%m/%d')

    def _formatar_valor(self, valor) -> float:
        """Formata valor para float"""
        if valor:
            try:
                return float(valor)
            except (ValueError, TypeError):
                return 0.0
        return 0.0

    @staticmethod
    def _chave_nosso_numero(valor) -> str:
        """Só letras e dígitos, em maiúsculas, sem zeros à esquerda ('000023-1' → '231')."""
        return re.sub(r'[^0-9A-Za-z]', '', str(valor or '')).upper().lstrip('0')

    def _indice_nosso_numero(self, conta_bancaria) -> list:
        """
        Índice dos boletos da conta do retorno, por nosso número normalizado.

        Só entram parcelas da própria conta (e, por consequência, da imobiliária
        dela): um retorno nunca baixa nem rejeita boleto de outra conta.
        Três níveis, do mais forte ao mais fraco — o retorno pode trazer o valor
        impresso (com carteira/convênio/DV), o sequencial com DV ou só o sequencial:
          1. nosso_numero / nosso_numero_formatado gravados
          2. sequencial + DV
          3. sequencial
        """
        from financeiro.models import Parcela

        niveis = [{}, {}, {}]
        if not conta_bancaria:
            return niveis
        parcelas = (
            Parcela.objects.filter(conta_bancaria=conta_bancaria)
            .exclude(nosso_numero='')
            .select_related('conta_bancaria')
        )
        for p in parcelas:
            seq = p.get_nosso_numero_sequencial(conta_bancaria)
            dv = self._chave_nosso_numero(p.nosso_numero_dv) if p.nosso_numero_dv else ''
            chaves = (
                {self._chave_nosso_numero(p.nosso_numero),
                 self._chave_nosso_numero(p.nosso_numero_formatado)},
                {self._chave_nosso_numero(f'{seq}{dv}')} if seq and dv else set(),
                {self._chave_nosso_numero(seq)} if seq else set(),
            )
            for nivel, conjunto in zip(niveis, chaves):
                for chave in conjunto - {''}:
                    nivel.setdefault(chave, set()).add(p.pk)
        return niveis

    def _buscar_parcela_por_nosso_numero(self, nosso_numero: str, conta_bancaria=None, indice=None,
                                         registro=None):
        """
        Busca a Parcela da conta do retorno pelo nosso número, com correspondência
        exata após normalização (zeros à esquerda, separadores e DV).
        Sem correspondência única, devolve None (ver `_identificar_parcela`).
        """
        parcela, _ = self._identificar_parcela(nosso_numero, conta_bancaria, indice, registro)
        return parcela

    # Campos do registro de retorno que trazem o número do documento (seu número).
    _CAMPOS_DOCUMENTO_RETORNO = ('documento_numero', 'numero_documento', 'seu_numero')

    @classmethod
    def _documento_do_registro(cls, registro) -> str:
        for campo in cls._CAMPOS_DOCUMENTO_RETORNO:
            valor = str((registro or {}).get(campo) or '').strip()
            if cls._chave_nosso_numero(valor):
                return valor
        return ''

    def _desempatar(self, parcelas, registro, conta_bancaria) -> list:
        """
        D16: reduz os candidatos com o mesmo nosso número usando os demais
        dados do registro de retorno, nesta ordem:
          1. carteira (quando o nosso número gravado traz "carteira/…");
          2. convênio (quando o nosso número gravado traz um prefixo antes
             do sequencial, como no BB: convênio + sequencial);
          3. número do documento (seu número).
        Um critério só elimina candidatos que têm o dado e ele é diferente do
        registro; quem não tem o dado continua. Se um critério eliminaria
        todos, ele é ignorado (os dados se contradizem: fica para o operador).
        """
        registro = registro or {}
        chave = self._chave_nosso_numero

        def _carteira(p):
            bruto = str(p.nosso_numero_formatado or p.nosso_numero or '')
            return chave(bruto.split('/', 1)[0]) if '/' in bruto else None

        def _convenio(p):
            digitos = chave(re.sub(r'\D', '', str(p.nosso_numero_formatado or p.nosso_numero or '')))
            seq = p.get_nosso_numero_sequencial(conta_bancaria) or ''
            # Só há convênio identificável quando sobra prefixo além de sequencial + DV
            if '/' in str(p.nosso_numero_formatado or p.nosso_numero or '') or len(digitos) <= len(seq) + 2:
                return None
            return digitos

        def _documento(p):
            return chave(p.numero_documento) or None

        criterios = [
            (chave(registro.get('carteira')), _carteira, lambda valor, ref: valor == ref),
            (chave(registro.get('convenio')), _convenio, lambda valor, ref: valor.startswith(ref)),
            (chave(self._documento_do_registro(registro)), _documento, lambda valor, ref: valor == ref),
        ]
        restantes = list(parcelas)
        for referencia, extrair, confere in criterios:
            if not referencia or len(restantes) <= 1:
                continue
            filtrados = []
            for p in restantes:
                valor = extrair(p)
                if valor is None or confere(valor, referencia):
                    filtrados.append(p)
            if filtrados:
                restantes = filtrados
        return restantes

    def _identificar_parcela(self, nosso_numero: str, conta_bancaria=None, indice=None, registro=None):
        """
        Identifica a parcela de um registro de retorno: (parcela, candidatas).

        Só considera boletos da conta do retorno. A parcela é lida do banco a
        cada chamada: registros anteriores do mesmo arquivo podem tê-la alterado.
          - Correspondência única → (parcela, []).
          - Vários boletos com o mesmo nosso número: desempata pelos dados do
            registro (D16). Sobrando um, processa normalmente; senão devolve
            (None, [candidatas]) e nada é baixado.
          - Sem correspondência → (None, []): "Parcela não encontrada".
        """
        from financeiro.models import Parcela

        chave = self._chave_nosso_numero(nosso_numero)
        if not chave or not conta_bancaria:
            return None, []
        if indice is None:
            indice = self._indice_nosso_numero(conta_bancaria)
        for nivel in indice:
            pks = nivel.get(chave)
            if not pks:
                continue
            candidatas = list(
                Parcela.objects.filter(pk__in=pks, conta_bancaria=conta_bancaria).order_by('pk')
            )
            if len(candidatas) > 1:
                candidatas = self._desempatar(candidatas, registro, conta_bancaria)
            if len(candidatas) == 1:
                return candidatas[0], []
            if candidatas:
                logger.warning(
                    "[Retorno] Nosso número %s ambíguo na conta %s (%d boletos) — item não baixado",
                    nosso_numero, conta_bancaria, len(candidatas),
                )
            return None, candidatas
        return None, []

    @staticmethod
    def mensagem_nosso_numero_ambiguo(quantidade: int, tipo_ocorrencia: str = 'LIQUIDACAO') -> str:
        """Mensagem da D16 para o registro com nosso número ambíguo."""
        extenso = {2: 'dois', 3: 'três', 4: 'quatro', 5: 'cinco', 6: 'seis',
                   7: 'sete', 8: 'oito', 9: 'nove', 10: 'dez'}
        return (
            f'Foram encontrados {extenso.get(quantidade, quantidade)} boletos com o mesmo '
            'nosso número nesta conta bancária. '
            + ('Nenhum pagamento foi registrado. ' if tipo_ocorrencia == 'LIQUIDACAO'
               else 'Nenhum boleto foi alterado. ')
            + 'Selecione o boleto correspondente para concluir a conciliação.'
        )

    @staticmethod
    def _mensagem_erro_remessa(response, layout) -> str:
        """
        Traduz a recusa do motor (4xx) em mensagem acionável: o motivo real vem
        em `validation_errors` — sem isso a tela só dizia "verifique os logs".
        """
        detalhes = []
        try:
            corpo = response.json()
            for item in (corpo.get('validation_errors') or []):
                if isinstance(item, dict):
                    for campo, msgs in item.items():
                        msgs = msgs if isinstance(msgs, (list, tuple)) else [msgs]
                        detalhes.append(f"{campo}: {'; '.join(str(m) for m in msgs)}")
                else:
                    detalhes.append(str(item))
            if not detalhes and corpo.get('error'):
                detalhes.append(str(corpo['error']))
        except Exception:
            pass
        if any('Classe de remessa não encontrada' in d for d in detalhes):
            nome = str(layout).replace('_', ' ')
            return (f'Este banco não possui layout {nome} no motor de cobrança. '
                    'Gere a remessa no outro layout (CNAB 240/400).')
        if detalhes:
            msg = 'Remessa recusada pelo motor de cobrança: ' + ' | '.join(detalhes)[:300]
            # "registro N com X posições": um dado da conta não cabe no layout
            # (ou falta, como o DV da agência na Caixa).
            if any(re.search(r'registro \d+ com \d+ posi', d) for d in detalhes):
                msg += (' — confira, na conta bancária, agência, conta e dígitos '
                        'verificadores, e o número do documento.')
            return msg
        return (f'O motor de cobrança retornou HTTP {response.status_code}. '
                'Verifique os logs do servidor e se a API está operacional.')

    def _parsear_numero_dv(self, valor: str) -> tuple:
        """Separa número e dígito verificador. Aceita '1234-5' ou '1234 5' ou '1234'."""
        if not valor:
            return '', ''
        for sep in ['-', ' ']:
            if sep in valor:
                partes = valor.split(sep, 1)
                return partes[0].strip(), partes[1].strip()
        return valor.strip(), ''

    def _montar_dados_boleto(self, parcela, conta_bancaria) -> dict:
        """
        Monta os dados de um boleto para o BRCobranca.
        """
        contrato = parcela.contrato
        comprador = contrato.comprador
        imobiliaria = contrato.imobiliaria

        # Determinar tipo de documento do comprador
        cpf_cnpj = self._formatar_cpf_cnpj(
            comprador.cnpj if comprador.cnpj else comprador.cpf
        )

        # Montar endereco completo
        endereco_sacado = f"{comprador.endereco or ''}"
        if comprador.numero:
            endereco_sacado += f", {comprador.numero}"
        if comprador.complemento:
            endereco_sacado += f" - {comprador.complemento}"

        agencia_num, agencia_dv = self._parsear_numero_dv(conta_bancaria.agencia)
        conta_num, conta_dv = self._parsear_numero_dv(conta_bancaria.conta)

        convenio = conta_bancaria.convenio or ''
        # Para Banco do Brasil, convenio é obrigatório; formata com zeros à esquerda (7 dígitos)
        if conta_bancaria.banco == '001' and convenio:
            convenio = ''.join(filter(str.isdigit, convenio)).zfill(7)[:8]

        boleto_data = {
            # Identificacao
            'nosso_numero': parcela.get_nosso_numero_sequencial(conta_bancaria) or '1',
            'documento_numero': parcela.numero_documento or '',

            # Valores e datas
            'valor': self._formatar_valor(parcela.valor_boleto or parcela.valor_atual),
            'data_vencimento': self._formatar_data(parcela.data_vencimento),
            # _formatar_data lida corretamente com datetime aware (UTC→local)
            'data_documento': self._formatar_data(
                parcela.data_geracao_boleto if parcela.data_geracao_boleto else timezone.now()
            ),

            # Campos obrigatórios da classe Base BRCobranca
            'moeda': '9',
            'especie': 'R$',
            'especie_documento': 'DM',
            'aceite': 'S',

            # Dados do sacado (pagador) — nomes corretos do BRCobranca
            'sacado': comprador.nome[:60],
            'sacado_documento': cpf_cnpj,
            'sacado_endereco': endereco_sacado[:80],

            # Dados do cedente (recebedor)
            'cedente': (imobiliaria.razao_social or imobiliaria.nome)[:60],
            'documento_cedente': self._formatar_cpf_cnpj(imobiliaria.cnpj),

            # Dados bancários
            'agencia': agencia_num,
            'conta_corrente': conta_num,
            'convenio': convenio,
            'carteira': conta_bancaria.carteira or '',

            # Instrucoes
            'instrucao1': f'Parcela {parcela.numero_parcela}/{contrato.numero_parcelas} - Contrato {contrato.numero_contrato}',
            'instrucao2': '',
            'instrucao3': '',
            'instrucao4': '',

            # Local de pagamento
            'local_pagamento': 'Pagavel em qualquer banco ate o vencimento',
        }

        # Campos específicos por banco
        banco = conta_bancaria.banco

        # Sicredi (748): posto e byte_idt obrigatórios
        if banco == '748':
            boleto_data['posto'] = getattr(conta_bancaria, 'posto', '') or '01'
            boleto_data['byte_idt'] = getattr(conta_bancaria, 'byte_idt', '') or '2'

        # Caixa Econômica (104): emissao e codigo_beneficiario obrigatórios
        elif banco == '104':
            boleto_data['emissao'] = getattr(conta_bancaria, 'emissao', '') or '4'
            codigo_benef = getattr(conta_bancaria, 'codigo_beneficiario', '') or conta_bancaria.convenio or ''
            boleto_data['codigo_beneficiario'] = codigo_benef

        # Sicoob (756): variacao e quantidade
        elif banco == '756':
            boleto_data['variacao'] = '01'
            boleto_data['quantidade'] = '001'
            codigo_benef = getattr(conta_bancaria, 'codigo_beneficiario', '')
            if codigo_benef:
                boleto_data['codigo_beneficiario'] = codigo_benef

        return boleto_data

    def _montar_dados_pagamento_remessa(self, parcela, conta_bancaria, layout='CNAB_240') -> dict:
        """
        Monta dados de pagamento para a API /api/remessa (Brcobranca::Remessa::Pagamento).

        Os campos do Pagamento de remessa seguem o schema Pagamento da spec OpenAPI:
        sacado, sacado_documento, sacado_endereco, sacado_cidade, sacado_uf, sacado_cep
        """
        contrato = parcela.contrato
        comprador = contrato.comprador

        cpf_cnpj = self._formatar_cpf_cnpj(
            comprador.cnpj if getattr(comprador, 'cnpj', None) else comprador.cpf
        )

        logradouro = getattr(comprador, 'logradouro', None) or getattr(comprador, 'endereco', None) or ''
        numero_end = getattr(comprador, 'numero', '') or ''
        rua = f"{logradouro}, {numero_end}".strip(', ') if numero_end else logradouro

        bairro = getattr(comprador, 'bairro', '') or ''
        cidade = getattr(comprador, 'cidade', '') or ''
        uf = getattr(comprador, 'estado', '') or ''
        cep = re.sub(r'\D', '', getattr(comprador, 'cep', '') or '')[:8].zfill(8)

        from django.utils import timezone as _tz
        data_emissao = (
            parcela.data_geracao_boleto if parcela.data_geracao_boleto
            else _tz.now()
        )

        # Número do documento: o CNAB 400 tem 10 posições e o Cobrança_API não
        # corta — texto maior estoura o registro e a remessa inteira é recusada.
        # Mantém os 10 primeiros, como o motor antigo gravava.
        limite_documento = 10 if layout == 'CNAB_400' else 25
        return {
            'nosso_numero': parcela.get_nosso_numero_sequencial(conta_bancaria) or '1',
            'numero': (parcela.numero_documento or '')[:limite_documento],
            'valor': self._formatar_valor(parcela.valor_boleto or parcela.valor_atual),
            'data_vencimento': self._formatar_data(parcela.data_vencimento),
            'data_emissao': self._formatar_data(data_emissao),
            'sacado': comprador.nome[:40],
            'sacado_documento': cpf_cnpj,
            'sacado_endereco': rua[:40],
            'sacado_cep': cep,
            'sacado_cidade': cidade[:15],
            'sacado_uf': uf[:2],
        }

    def gerar_remessa(
        self,
        parcelas: List,
        conta_bancaria,
        layout: str = 'CNAB_240',
        arquivo_para_atualizar=None,
    ) -> Dict:
        """
        Gera arquivo de remessa CNAB para um conjunto de parcelas.

        Args:
            parcelas: Lista de parcelas com boletos gerados
            conta_bancaria: ContaBancaria para a remessa
            layout: Layout do arquivo (CNAB_240 ou CNAB_400)

        Returns:
            dict: Resultado com arquivo gerado e estatisticas
        """
        from financeiro.models import ArquivoRemessa, ItemRemessa

        # Boleto-API (C6/Sicoob): cobrança registrada não gera remessa CNAB.
        # A conciliação ocorre por evento push (webhook), não por arquivo.
        if getattr(conta_bancaria, 'provider', 'pycobranca') in PROVIDERS_BOLETO_API:
            return {
                'sucesso': False,
                'erro': (
                    f'Conta {conta_bancaria} usa cobrança registrada via Boleto-API '
                    f'({conta_bancaria.get_provider_display()}). Esses boletos não entram '
                    'em remessa CNAB — a baixa é conciliada automaticamente pelo banco.'
                ),
            }

        # Banco e layout precisam ser atendidos pelo motor (remessa e retorno)
        from . import bancos as _bancos
        if not BANCOS_BRCOBRANCA.get(conta_bancaria.banco):
            return {
                'sucesso': False,
                'erro': (
                    f'O banco {conta_bancaria.banco or "(vazio)"} da conta {conta_bancaria} não é '
                    'atendido pelo motor de cobrança offline — não há remessa CNAB para ele.'
                ),
            }
        # Na geração bloqueia só o que o motor não gera; a exigência de layout que
        # também lê o retorno vale no cadastro da conta (não trava contas antigas).
        if _bancos.layouts_cnab(conta_bancaria.banco) and not _bancos.suporta_cnab(conta_bancaria.banco, layout):
            disponiveis = ', '.join(l.replace('_', ' ') for l in _bancos.layouts_cnab(conta_bancaria.banco))
            return {
                'sucesso': False,
                'erro': (
                    f'{_bancos.nome(conta_bancaria.banco)} não gera remessa em {layout.replace("_", " ")} '
                    f'no motor de cobrança. Layouts disponíveis: {disponiveis}.'
                ),
            }

        # Validar conta bancária para bancos com campos obrigatórios
        if conta_bancaria.banco == '001' and not conta_bancaria.convenio:
            return {
                'sucesso': False,
                'erro': (
                    'Banco do Brasil requer o campo "Convênio" preenchido na conta bancária. '
                    'Acesse Configurações → Conta Bancária e informe o número do convênio.'
                )
            }
        if conta_bancaria.banco == '033' and not conta_bancaria.convenio:
            return {
                'sucesso': False,
                'erro': (
                    'Santander requer o campo "Convênio" preenchido na conta bancária (7 dígitos). '
                    'Acesse Configurações → Conta Bancária e informe o número do convênio.'
                )
            }
        if conta_bancaria.banco == '104' and not conta_bancaria.convenio:
            return {
                'sucesso': False,
                'erro': (
                    'Caixa Econômica requer o campo "Convênio" preenchido na conta bancária (6 dígitos). '
                    'Acesse Configurações → Conta Bancária e informe o número do convênio.'
                )
            }
        if conta_bancaria.banco == '336' and not conta_bancaria.convenio:
            return {
                'sucesso': False,
                'erro': (
                    'C6 Bank requer o campo "Convênio" (código do beneficiário, 12 dígitos) '
                    'preenchido na conta bancária. '
                    'Acesse Configurações → Conta Bancária e informe o número do convênio.'
                )
            }
        if conta_bancaria.banco == '748':
            posto = getattr(conta_bancaria, 'posto', '') or ''
            byte_idt = getattr(conta_bancaria, 'byte_idt', '') or ''
            if not posto:
                return {
                    'sucesso': False,
                    'erro': (
                        'Sicredi requer o campo "Posto" preenchido na conta bancária (2 dígitos). '
                        'Acesse Configurações → Conta Bancária e informe o Posto.'
                    )
                }
            if not byte_idt:
                return {
                    'sucesso': False,
                    'erro': (
                        'Sicredi requer o campo "Byte IDT" preenchido na conta bancária (1 dígito, geralmente "2"). '
                        'Acesse Configurações → Conta Bancária e informe o Byte IDT.'
                    )
                }
        if conta_bancaria.banco == '756' and not conta_bancaria.convenio:
            return {
                'sucesso': False,
                'erro': (
                    'Sicoob requer o campo "Convênio" preenchido na conta bancária '
                    '(código de cedente, 7-9 dígitos fornecido pelo banco). '
                    'Acesse Configurações → Conta Bancária e informe o número do convênio.'
                )
            }

        # Validar parcelas. O CNAB é exclusivo do modo offline: parcelas emitidas
        # em cobrança registrada (Parcela.provider = c6/sicoob) ficam de fora
        # mesmo que passadas explicitamente — elas já estão registradas no banco
        # e conciliam por webhook.
        parcelas_validas = [
            p for p in parcelas
            if p.tem_boleto and not p.pago
            and (getattr(p, 'provider', '') or '') not in PROVIDERS_BOLETO_API
        ]
        if not parcelas_validas:
            return {
                'sucesso': False,
                'erro': 'Nenhuma parcela valida para remessa'
            }

        # Número de remessa: preservar o existente ao atualizar, ou incrementar
        if arquivo_para_atualizar:
            numero_remessa = arquivo_para_atualizar.numero_remessa
        else:
            ultimo = ArquivoRemessa.objects.filter(
                conta_bancaria=conta_bancaria
            ).order_by('-numero_remessa').first()
            numero_remessa = (ultimo.numero_remessa + 1) if ultimo else 1

        # Montar dados para BRCobranca
        banco = self._get_banco_brcobranca(conta_bancaria.banco)
        imobiliaria = conta_bancaria.imobiliaria

        # Agência e DV vão SEPARADOS (agencia + digito_agencia). Juntos
        # ("30731"), o motor lê uma agência de 5 dígitos: o BB grava a agência
        # errada no header e a Caixa recusa o arquivo. Sicoob/Sicredi: sem DV.
        agencia_num, agencia_dv = self._parsear_numero_dv(conta_bancaria.agencia)
        conta_num, conta_dv = self._parsear_numero_dv(conta_bancaria.conta)
        _bancos_agencia_sem_dv = {'756', '748'}
        agencia_remessa = agencia_num
        digito_agencia = (
            agencia_dv
            if layout == 'CNAB_240' and agencia_dv and conta_bancaria.banco not in _bancos_agencia_sem_dv
            else ''
        )

        dados_empresa = {
            'empresa_mae': imobiliaria.razao_social or imobiliaria.nome,
            'documento_cedente': self._formatar_cpf_cnpj(imobiliaria.cnpj),
            'agencia': agencia_remessa,
            'conta_corrente': conta_num,
            'digito_conta': conta_dv,
            'convenio': conta_bancaria.convenio or '',
            'carteira': conta_bancaria.carteira or '',
            'sequencial_remessa': numero_remessa,
        }
        if digito_agencia:
            dados_empresa['digito_agencia'] = digito_agencia

        # Campos extras por banco
        codigo_banco = conta_bancaria.banco
        carteira_str = conta_bancaria.carteira or ''
        if codigo_banco == '001':
            # BB: variacao = carteira zero-padded a 3 dígitos
            variacao = re.sub(r'\D', '', carteira_str).zfill(3)[:3]
            if layout == 'CNAB_240':
                dados_empresa['variacao'] = variacao
            else:
                dados_empresa['variacao_carteira'] = variacao
        elif codigo_banco == '237':
            # Bradesco: codigo_empresa obrigatório
            dados_empresa['codigo_empresa'] = conta_bancaria.convenio or ''
        elif codigo_banco == '336':
            # C6 Bank (CNAB400): a remessa exige 'codigo_beneficiario' (até 12 dígitos),
            # NÃO o campo 'convenio'. Carteira deve ser '10' (emissão banco) ou
            # '20' (emissão cliente) — brcobranca valida via inclusion.
            dados_empresa['codigo_beneficiario'] = re.sub(r'\D', '', conta_bancaria.convenio or '')[:12]
            if not carteira_str:
                dados_empresa['carteira'] = '10'
        elif codigo_banco == '756':
            # Sicoob: sequencial_remessa vai como NÚMERO (o motor completa as
            # 7 posições). Em texto ('0000001') o header sai com 241 posições
            # e o Cobrança_API recusa a remessa.
            dados_empresa['sequencial_remessa'] = int(str(numero_remessa)[-7:] or 0)
            # brcobranca ≥12.9.0 normaliza automaticamente carteira (rjust 2) e convenio (rjust 9)
            # na remessa. Formatamos aqui como defesa extra para versões anteriores.
            dados_empresa['carteira'] = re.sub(r'\D', '', carteira_str).zfill(2)[:2] or '01'
            conv_digits = re.sub(r'\D', '', conta_bancaria.convenio or '')
            dados_empresa['convenio'] = conv_digits.zfill(9)[:9]
            # CNAB240 Sicoob: a agência é de 4 dígitos SEM dígito verificador e a
            # classe Brcobranca::Remessa::Cnab240::Sicoob NÃO possui o setter
            # `agencia_dv=` — enviá-lo causa HTTP 400 ("undefined method
            # `agencia_dv='"). O DV da agência não entra na remessa do Sicoob.
            dados_empresa.pop('agencia_dv', None)

        # Pagamentos com campos corretos do Brcobranca::Remessa::Pagamento
        pagamentos = []
        valor_total = Decimal('0.00')
        for parcela in parcelas_validas:
            pagamentos.append(self._montar_dados_pagamento_remessa(parcela, conta_bancaria, layout))
            valor_total += parcela.valor_boleto or parcela.valor_atual

        try:
            # A API /api/remessa espera multipart/form-data:
            #   - bank   → campo de formulário (ex: 'banco_brasil')
            #   - type   → campo de formulário ('cnab240' ou 'cnab400')
            #   - data   → arquivo JSON (empresa + pagamentos)
            # Resposta: conteúdo CNAB bruto (text/plain).
            tipo_cnab = 'cnab240' if layout == 'CNAB_240' else 'cnab400'
            data_remessa = {
                **dados_empresa,
                'pagamentos': pagamentos,
            }

            descricao_conta = getattr(conta_bancaria, 'descricao', None) or str(conta_bancaria)
            logger.info(
                "[Remessa] conta=%s banco=%s layout=%s boletos=%d valor=R$%.2f",
                descricao_conta, banco, tipo_cnab, len(pagamentos), float(valor_total)
            )

            if logger.isEnabledFor(logging.DEBUG) and pagamentos:
                p0 = pagamentos[0]
                logger.debug(
                    "[Remessa] payload[0] data_vencimento=%r data_emissao=%r",
                    p0.get('data_vencimento'), p0.get('data_emissao')
                )

            # Warm-up (1x por lote): acorda o Render free antes do 1º POST para
            # evitar 429 de cold start conta a conta. Best-effort — se falhar, o
            # backoff longo abaixo ainda cobre a janela de wake.
            self._warm_up()

            # Cooldown pós-geração de boletos: se a remessa foi acionada logo
            # após um burst de geração (HU-24 → HU-23, requests encadeados),
            # aguarda a cota do rate limit se recuperar antes do primeiro POST.
            from .brcobranca_throttle import aguardar_cooldown_remessa
            aguardar_cooldown_remessa()

            # Retry com backoff longo para status TRANSIENTES (429/502/503/504):
            # cobre o cold start do Render free (~30s para acordar). A soma do
            # backoff (5+10+20+30 ≈ 65s) dá tempo do serviço acordar; só após
            # esgotar é que vira erro ao usuário.
            _response = None
            _t0 = time.monotonic()
            # pix=true ativa segmento PIX no CNAB quando conta tem chave PIX
            _params_remessa: dict = {'bank': banco, 'type': tipo_cnab}
            if getattr(conta_bancaria, 'chave_pix', ''):
                _params_remessa['pix'] = 'true'

            _backoff = self.backoff_transiente
            _max_tentativas = len(_backoff) + 1
            for _tentativa in range(_max_tentativas):
                _response = requests.post(
                    f'{self.brcobranca_url}/api/remessa',
                    params=_params_remessa,
                    files={'data': ('remessa.json',
                                    json.dumps(data_remessa).encode('utf-8'),
                                    'application/json')},
                    headers={'Accept': 'application/vnd.BoletoApi-v1+json'},
                    timeout=self.timeout,
                )
                if _response.status_code not in STATUS_TRANSIENTES:
                    break
                # Última tentativa: não dorme — sai do laço e trata como erro.
                if _tentativa >= _max_tentativas - 1:
                    break
                # Backoff longo da tentativa atual; respeita Retry-After do
                # servidor quando presente (nunca menor que o passo, com teto no
                # maior passo para não travar a requisição síncrona).
                _passo = _backoff[_tentativa]
                _retry_after = (_response.headers.get('Retry-After') or '').strip()
                if _retry_after.isdigit():
                    _wait = min(max(int(_retry_after), _passo), _backoff[-1])
                else:
                    _wait = _passo
                logger.warning(
                    "[Remessa] BRCobranca HTTP %d (transiente/cold start) conta=%s "
                    "banco=%s — aguardando %ds antes de nova tentativa (%d/%d)",
                    _response.status_code, descricao_conta, banco, _wait,
                    _tentativa + 1, _max_tentativas
                )
                time.sleep(_wait)

            response = _response
            _elapsed = time.monotonic() - _t0

            if response.status_code == 200:
                # API retorna conteúdo CNAB bruto (text/plain)
                arquivo_content = response.content
                if arquivo_content:

                    # Criar registro no banco
                    with transaction.atomic():
                        # Nome do arquivo
                        data_atual = timezone.now()
                        nome_arquivo = f"CB{data_atual.strftime('%d%m')}{numero_remessa:02d}.REM"

                        if arquivo_para_atualizar:
                            from financeiro.models import StatusArquivoRemessa
                            arquivo_remessa = arquivo_para_atualizar
                            # Deletar itens antigos dentro da transação (somente no sucesso)
                            arquivo_remessa.itens.all().delete()
                            arquivo_remessa.quantidade_boletos = len(parcelas_validas)
                            arquivo_remessa.valor_total = valor_total
                            arquivo_remessa.nome_arquivo = nome_arquivo
                            arquivo_remessa.status = StatusArquivoRemessa.GERADO
                            arquivo_remessa.erro_mensagem = ''
                            arquivo_remessa.save(update_fields=[
                                'quantidade_boletos', 'valor_total', 'nome_arquivo',
                                'status', 'erro_mensagem',
                            ])
                            arquivo_remessa.arquivo.save(
                                nome_arquivo, ContentFile(arquivo_content), save=True
                            )
                        else:
                            arquivo_remessa = ArquivoRemessa.objects.create(
                                conta_bancaria=conta_bancaria,
                                numero_remessa=numero_remessa,
                                layout=layout,
                                nome_arquivo=nome_arquivo,
                                quantidade_boletos=len(parcelas_validas),
                                valor_total=valor_total,
                            )
                            arquivo_remessa.arquivo.save(
                                nome_arquivo, ContentFile(arquivo_content), save=True
                            )

                        # Criar itens
                        ItemRemessa.objects.bulk_create([
                            ItemRemessa(
                                arquivo_remessa=arquivo_remessa,
                                parcela=parcela,
                                nosso_numero=parcela.nosso_numero,
                                valor=parcela.valor_boleto or parcela.valor_atual,
                                data_vencimento=parcela.data_vencimento,
                            )
                            for parcela in parcelas_validas
                        ])

                    logger.info(
                        "[Remessa] #%d gerada via BRCobranca: conta=%s boletos=%d "
                        "valor=R$%.2f elapsed=%.1fs",
                        numero_remessa, descricao_conta, len(parcelas_validas),
                        float(valor_total), _elapsed
                    )

                    return {
                        'sucesso': True,
                        'arquivo_remessa': arquivo_remessa,
                        'numero_remessa': numero_remessa,
                        'quantidade_boletos': len(parcelas_validas),
                        'valor_total': valor_total,
                        'arquivo_path': arquivo_remessa.arquivo.path,
                    }
                else:
                    erro_msg = 'BRCobranca nao retornou arquivo de remessa'
                    if arquivo_para_atualizar:
                        arquivo_para_atualizar.marcar_erro(erro_msg)
                    return {
                        'sucesso': False,
                        'erro': erro_msg,
                    }
            else:
                # HTTP error (transiente persistente após backoff, 4xx, 5xx…)
                erro_body = response.text[:500]
                logger.error(
                    "[Remessa] ERRO BRCobranca HTTP %d — conta=%s banco=%s layout=%s\n"
                    "  → Verifique se a API BRCobranca está rodando e aceitando requisições.\n"
                    "  → URL: %s\n"
                    "  → Resposta: %s",
                    response.status_code, descricao_conta, banco, layout,
                    f'{self.brcobranca_url}/api/remessa', erro_body,
                )
                if response.status_code in STATUS_TRANSIENTES:
                    # Cold start do Render free: o serviço ainda estava reiniciando
                    # e não acordou dentro do backoff longo. Mensagem amigável —
                    # evita falar em "limite de requisições", que confunde.
                    erro_msg = (
                        'A API de cobrança estava reiniciando e não respondeu a tempo. '
                        'Tente novamente em ~1 minuto.'
                    )
                else:
                    erro_msg = self._mensagem_erro_remessa(response, layout)
                if arquivo_para_atualizar:
                    arquivo_para_atualizar.marcar_erro(erro_msg)
                return {
                    'sucesso': False,
                    'erro': erro_msg,
                }

        except requests.exceptions.ConnectionError as e:
            logger.error(
                "[Remessa] ERRO DE CONEXÃO com BRCobranca — conta=%s banco=%s\n"
                "  → A API não está acessível em: %s\n"
                "  → Confirme que o container/serviço BRCobranca está rodando.\n"
                "  → Detalhe: %s",
                descricao_conta, banco, self.brcobranca_url, e,
            )
            erro_msg = (
                'Não foi possível conectar à API BRCobranca. '
                'Verifique se o serviço está ativo e acessível.'
            )
            if arquivo_para_atualizar:
                arquivo_para_atualizar.marcar_erro(erro_msg)
            return {
                'sucesso': False,
                'erro': erro_msg,
            }
        except Exception as e:
            logger.exception(
                "[Remessa] ERRO INESPERADO — conta=%s banco=%s: %s",
                descricao_conta, banco, e,
            )
            erro_msg = str(e)
            if arquivo_para_atualizar:
                arquivo_para_atualizar.marcar_erro(erro_msg)
            return {
                'sucesso': False,
                'erro': erro_msg,
            }

    def regenerar_remessa(self, arquivo_remessa) -> Dict:
        """
        Regenera um arquivo de remessa existente.
        Usa os mesmos boletos do arquivo original.
        """
        from financeiro.models import StatusArquivoRemessa
        if arquivo_remessa.status not in [
            StatusArquivoRemessa.GERADO, StatusArquivoRemessa.ERRO
        ]:
            return {
                'sucesso': False,
                'erro': 'Apenas remessas com status GERADO ou ERRO podem ser regeneradas'
            }

        # Obter parcelas do arquivo original (sem deletar — a deleção ocorre
        # dentro de gerar_remessa somente após sucesso da API, em transação atômica)
        itens = arquivo_remessa.itens.select_related('parcela').all()
        parcelas = [item.parcela for item in itens]

        if not parcelas:
            return {
                'sucesso': False,
                'erro': 'Remessa não possui boletos associados para regenerar',
            }

        # Regenerar atualizando o mesmo registro (sem criar novo ArquivoRemessa)
        return self.gerar_remessa(
            parcelas,
            arquivo_remessa.conta_bancaria,
            arquivo_remessa.layout,
            arquivo_para_atualizar=arquivo_remessa,
        )

    def processar_retorno(self, arquivo_retorno, user=None) -> Dict:
        """
        Processa um arquivo de retorno CNAB via API BRCobrança (POST /api/retorno).
        Não existe parsing local — todo processamento é delegado à API.
        """
        from financeiro.models import ItemRetorno, StatusArquivoRetorno
        from .retorno_situacao import normalizar_motivos

        try:
            arquivo_retorno.arquivo.seek(0)
            conteudo = arquivo_retorno.arquivo.read()

            # Detectar layout pelo comprimento da primeira linha. Só o fim de
            # linha é removido: o header CNAB 240 termina em brancos (posições
            # 232 a 240) e as posições do código do banco não podem se deslocar.
            try:
                primeira_linha = conteudo.decode('latin-1').split('\n')[0].rstrip('\r')
            except Exception:
                primeira_linha = conteudo.split(b'\n')[0].decode('latin-1', errors='replace').rstrip('\r')

            layout_detectado = (
                'CNAB_240' if 240 in (len(primeira_linha), len(primeira_linha.strip())) else 'CNAB_400'
            )
            formato_api = 'cnab240' if layout_detectado == 'CNAB_240' else 'cnab400'

            conta = arquivo_retorno.conta_bancaria
            banco = self._get_banco_brcobranca(getattr(conta, 'banco', '') or '')
            descricao_conta = getattr(conta, 'descricao', None) or str(conta)

            from . import bancos as _bancos
            _cod = getattr(conta, 'banco', '') or ''

            # Decisão 5: arquivo de outro banco é recusado antes de qualquer registro.
            aviso = ''
            banco_arquivo = codigo_banco_do_cabecalho(primeira_linha, layout_detectado)
            if banco_arquivo is None:
                aviso = MSG_BANCO_NAO_IDENTIFICADO
                logger.warning(
                    "[Retorno] banco não identificado no cabeçalho — arquivo pk=%s conta=%s",
                    arquivo_retorno.pk, descricao_conta,
                )
            elif not _mesmo_banco(banco_arquivo, _cod):
                msg = mensagem_banco_divergente(banco_arquivo, _cod)
                arquivo_retorno.status = StatusArquivoRetorno.ERRO
                arquivo_retorno.erro_mensagem = msg
                arquivo_retorno.save()
                return {'sucesso': False, 'erro': msg}

            _lidos = _bancos.layouts_retorno(_cod)
            if not banco or layout_detectado not in _lidos:
                if not banco:
                    msg = f'O banco {_cod or "(vazio)"} não é atendido pelo motor de cobrança offline.'
                elif not _lidos:
                    msg = f'O motor de cobrança não lê arquivo de retorno do {_bancos.nome(_cod)}.'
                else:
                    msg = (
                        f'O arquivo é {layout_detectado.replace("_", " ")}, mas o motor só lê o retorno do '
                        f'{_bancos.nome(_cod)} em {", ".join(l.replace("_", " ") for l in _lidos)}. '
                        'Peça ao banco o arquivo nesse layout.'
                    )
                arquivo_retorno.status = StatusArquivoRetorno.ERRO
                arquivo_retorno.erro_mensagem = msg
                arquivo_retorno.save()
                return {'sucesso': False, 'erro': msg}

            logger.info(
                "[Retorno] Enviando para BRCobrança — conta=%s banco=%s layout=%s bytes=%d",
                descricao_conta, banco, formato_api, len(conteudo)
            )

            try:
                response = requests.post(
                    f'{self.brcobranca_url}/api/retorno',
                    params={'bank': banco, 'type': formato_api},
                    files={'data': ('retorno.ret', io.BytesIO(conteudo), 'application/octet-stream')},
                    timeout=self.timeout,
                )
            except requests.exceptions.ConnectionError as e:
                logger.error(
                    "[Retorno] ERRO DE CONEXÃO com BRCobrança — conta=%s banco=%s\n"
                    "  → A API não está acessível em: %s\n"
                    "  → Confirme que o container/serviço BRCobrança está rodando.\n"
                    "  → Detalhe: %s",
                    descricao_conta, banco, self.brcobranca_url, e,
                )
                arquivo_retorno.status = StatusArquivoRetorno.ERRO
                arquivo_retorno.erro_mensagem = (
                    'Não foi possível conectar à API BRCobrança. '
                    'Verifique se o serviço está ativo.'
                )
                arquivo_retorno.save()
                return {'sucesso': False, 'erro': arquivo_retorno.erro_mensagem}

            if response.status_code != 200:
                erro_body = response.text[:500]
                logger.error(
                    "[Retorno] ERRO BRCobrança HTTP %d — conta=%s banco=%s layout=%s\n"
                    "  → URL: %s\n"
                    "  → Resposta: %s",
                    response.status_code, descricao_conta, banco, formato_api,
                    f'{self.brcobranca_url}/api/retorno', erro_body,
                )
                arquivo_retorno.status = StatusArquivoRetorno.ERRO
                arquivo_retorno.erro_mensagem = (
                    f'BRCobrança retornou HTTP {response.status_code}. '
                    'Verifique os logs do servidor.'
                )
                arquivo_retorno.save()
                return {'sucesso': False, 'erro': arquivo_retorno.erro_mensagem}

            try:
                dados = response.json()
            except Exception:
                logger.error(
                    "[Retorno] BRCobrança retornou resposta não-JSON: %s",
                    response.text[:200]
                )
                arquivo_retorno.status = StatusArquivoRetorno.ERRO
                arquivo_retorno.erro_mensagem = 'API BRCobrança retornou resposta inválida.'
                arquivo_retorno.save()
                return {'sucesso': False, 'erro': arquivo_retorno.erro_mensagem}

            # Cobrança_API: a resposta é a LISTA de registros; o BRCobrança
            # devolvia {"retornos": [...]}. Aceita os dois.
            if isinstance(dados, list):
                retornos = dados
            else:
                retornos = (dados or {}).get('retornos') or []
            arquivo_retorno.layout = layout_detectado

            total_registros = 0

            indice_nn = self._indice_nosso_numero(conta)
            # Um arquivo pode trazer várias ocorrências do mesmo título (ex.: entrada
            # confirmada e liquidação): cada registro vira um item. No reprocessamento,
            # o n-ésimo registro de (nosso número, ocorrência) reaproveita o n-ésimo item.
            vistos = {}

            with transaction.atomic():
                for reg in retornos:
                    total_registros += 1
                    try:
                        nosso_numero = str(reg.get('nosso_numero') or '').strip()
                        codigo_ocorrencia = str(reg.get('codigo_ocorrencia') or '')

                        def _to_dec(v):
                            try:
                                return Decimal(str(v)) if v is not None else Decimal('0.00')
                            except Exception:
                                return Decimal('0.00')

                        valor_titulo = _to_dec(reg.get('valor_titulo'))
                        valor_pago = _to_dec(reg.get('valor_pago'))

                        def _parse_date(s):
                            # ISO (AAAA-MM-DD, BRCobrança) ou como o banco
                            # escreveu (Cobrança_API): DDMMAA no CNAB 400 e
                            # DDMMAAAA no CNAB 240. Zerada = sem data.
                            if not s:
                                return None
                            texto = str(s).strip()
                            try:
                                parts = texto.split('-')
                                if len(parts) == 3:
                                    return datetime(int(parts[0]), int(parts[1]), int(parts[2])).date()
                                if texto.isdigit() and set(texto) != {'0'}:
                                    if len(texto) == 6:
                                        return datetime.strptime(texto, '%d%m%y').date()
                                    if len(texto) == 8:
                                        return datetime.strptime(texto, '%d%m%Y').date()
                            except Exception:
                                pass
                            return None

                        data_ocorrencia = _parse_date(reg.get('data_ocorrencia'))
                        data_credito = _parse_date(reg.get('data_credito'))

                        tipo_ocorrencia = 'OUTROS'
                        descricao = ''
                        if codigo_ocorrencia in OCORRENCIAS_CNAB:
                            tipo_ocorrencia, descricao = OCORRENCIAS_CNAB[codigo_ocorrencia]
                        # Decisão 8: o BRCobrança entrega o motivo só em `motivo_ocorrencia`
                        # (lista de códigos; ver docs/integracao/brcobranca-retorno.md).
                        # Cobrança_API: os códigos vêm em `motivos` (lista) e
                        # `motivo_ocorrencia` é o RÓTULO da ocorrência ("Liquidação
                        # normal") — não pode virar código de motivo.
                        if 'motivos' in reg:
                            motivo_ocorrencia = normalizar_motivos(reg.get('motivos'))
                        else:
                            bruto = reg.get('motivo_ocorrencia')
                            texto = ' '.join(map(str, bruto)) if isinstance(bruto, (list, tuple)) else str(bruto or '')
                            motivo_ocorrencia = (
                                normalizar_motivos(bruto)
                                if re.fullmatch(r'[\d\s,;/|]*', texto) else ''
                            )

                        parcela, candidatas = self._identificar_parcela(
                            nosso_numero, conta, indice=indice_nn, registro=reg,
                        )

                        chave_item = (nosso_numero, codigo_ocorrencia)
                        ordem = vistos.get(chave_item, 0)
                        vistos[chave_item] = ordem + 1
                        existentes = list(
                            ItemRetorno.objects.filter(
                                arquivo_retorno=arquivo_retorno,
                                nosso_numero=nosso_numero,
                                codigo_ocorrencia=codigo_ocorrencia,
                            ).order_by('id')
                        )
                        if ordem < len(existentes):
                            item = existentes[ordem]
                            if item.processado or item.aguardando_conciliacao:
                                # Já aplicado (não gera baixa nova) ou aguardando a
                                # escolha manual do boleto (D16): nada a refazer.
                                continue
                            # Falhou no processamento anterior: refaz com a
                            # identificação atual do boleto.
                            item.parcela = parcela
                            item.erro_processamento = ''
                            item.motivo_ocorrencia = motivo_ocorrencia
                            item.save(update_fields=[
                                'parcela', 'erro_processamento', 'motivo_ocorrencia', 'atualizado_em',
                            ])
                        else:
                            item = ItemRetorno.objects.create(
                                arquivo_retorno=arquivo_retorno,
                                nosso_numero=nosso_numero,
                                numero_documento=self._documento_do_registro(reg)[:25],
                                parcela=parcela,
                                codigo_ocorrencia=codigo_ocorrencia,
                                descricao_ocorrencia=descricao,
                                motivo_ocorrencia=motivo_ocorrencia,
                                tipo_ocorrencia=tipo_ocorrencia,
                                valor_titulo=valor_titulo,
                                valor_pago=valor_pago if valor_pago > 0 else None,
                                data_ocorrencia=data_ocorrencia,
                                data_credito=data_credito,
                            )
                        if candidatas:
                            # D16: nosso número ambíguo — nada é baixado; o item
                            # aguarda o operador escolher o boleto.
                            item.aguardando_conciliacao = True
                            item.erro_processamento = self.mensagem_nosso_numero_ambiguo(
                                len(candidatas), tipo_ocorrencia,
                            )
                            item.save(update_fields=[
                                'aguardando_conciliacao', 'erro_processamento', 'atualizado_em',
                            ])
                            item.parcelas_candidatas.set(candidatas)
                            continue

                        item.processar_baixa()

                    except Exception as e:
                        logger.exception("[Retorno] Erro ao processar registro: %s", e)

                arquivo_retorno.data_processamento = timezone.now()
                arquivo_retorno.processado_por = user
                totais = atualizar_totais_retorno(arquivo_retorno, total_registros=total_registros)
                registros_processados = totais['registros_processados']
                registros_erro = totais['registros_erro']
                valor_total_pago = totais['valor_total_pago']

            logger.info(
                "[Retorno] %d/%d registros processados, R$ %.2f pagos",
                registros_processados, total_registros, float(valor_total_pago)
            )

            return {
                'sucesso': True,
                'total_registros': total_registros,
                'registros_processados': registros_processados,
                'registros_erro': registros_erro,
                'valor_total_pago': valor_total_pago,
                'aviso': aviso,
            }

        except Exception as e:
            arquivo_retorno.status = StatusArquivoRetorno.ERRO
            arquivo_retorno.erro_mensagem = str(e)
            arquivo_retorno.save()
            logger.exception("[Retorno] Erro inesperado: %s", e)
            return {'sucesso': False, 'erro': str(e)}

    def obter_boletos_sem_remessa(
        self,
        conta_bancaria=None,
        imobiliaria_id=None,
        contrato_id=None,
        imobiliaria_ids=None,
    ) -> List:
        """
        Retorna parcelas com boleto gerado mas sem arquivo de remessa ativo.

        Inclui parcelas que:
        - Não estão em nenhuma remessa (itens_remessa__isnull=True)
        - Estão apenas em remessas com status ERRO (podem ser re-incluídas)

        Exclui parcelas em remessas ativas (GERADO, ENVIADO, PROCESSADO).
        Exclui contas com provedor Boleto-API (C6/Sicoob): essas conciliam por
        evento push (webhook), não por arquivo CNAB de remessa.
        """
        from financeiro.models import Parcela, StatusBoleto, StatusArquivoRemessa, ItemRemessa

        queryset = Parcela.objects.filter(
            status_boleto=StatusBoleto.GERADO,
            pago=False,
        ).exclude(
            # Boleto-API (C6/Sicoob): sem remessa CNAB — conciliação via webhook.
            # O CNAB é exclusivo do modo OFFLINE, então o corte considera o
            # provider QUE GEROU o boleto (Parcela.provider, gravado na emissão)
            # além do provider atual da conta — a conta pode ter trocado de modo
            # depois da emissão, e o arquivo tem de refletir como o boleto saiu.
            conta_bancaria__provider__in=PROVIDERS_BOLETO_API,
        ).exclude(
            provider__in=PROVIDERS_BOLETO_API,
        ).exclude(
            # HU-23 RN-18: itens REJEITADO não bloqueiam reinclusão
            itens_remessa__arquivo_remessa__status__in=[
                StatusArquivoRemessa.GERADO,
                StatusArquivoRemessa.ENVIADO,
                StatusArquivoRemessa.PROCESSADO,
            ],
            itens_remessa__status=ItemRemessa.Status.ATIVO,
        ).select_related(
            'contrato', 'contrato__comprador', 'contrato__imovel',
            'contrato__imobiliaria', 'conta_bancaria', 'conta_bancaria__imobiliaria'
        ).distinct()

        if conta_bancaria:
            queryset = queryset.filter(conta_bancaria=conta_bancaria)

        if imobiliaria_id:
            queryset = queryset.filter(contrato__imobiliaria_id=imobiliaria_id)

        if contrato_id:
            queryset = queryset.filter(contrato_id=contrato_id)

        # Escopo do usuário (lista de ids; None = sem restrição).
        if imobiliaria_ids is not None:
            queryset = queryset.filter(contrato__imobiliaria_id__in=imobiliaria_ids)

        return list(queryset.order_by('conta_bancaria', 'data_vencimento'))

    def obter_boletos_em_remessa_pendente(
        self,
        conta_bancaria=None,
        imobiliaria_id=None,
        contrato_id=None,
        imobiliaria_ids=None,
    ) -> List:
        """
        Retorna parcelas já incluídas em remessa com status GERADO (não enviada).
        Usado para exibir aviso de duplicata potencial.
        """
        from financeiro.models import Parcela, StatusBoleto, StatusArquivoRemessa

        queryset = Parcela.objects.filter(
            status_boleto=StatusBoleto.GERADO,
            pago=False,
            itens_remessa__arquivo_remessa__status=StatusArquivoRemessa.GERADO
        ).select_related(
            'contrato', 'contrato__comprador', 'conta_bancaria',
            'contrato__imobiliaria'
        ).prefetch_related('itens_remessa__arquivo_remessa').distinct()

        if conta_bancaria:
            queryset = queryset.filter(conta_bancaria=conta_bancaria)

        if imobiliaria_id:
            queryset = queryset.filter(contrato__imobiliaria_id=imobiliaria_id)

        if contrato_id:
            queryset = queryset.filter(contrato_id=contrato_id)

        # Escopo do usuário (lista de ids; None = sem restrição).
        if imobiliaria_ids is not None:
            queryset = queryset.filter(contrato__imobiliaria_id__in=imobiliaria_ids)

        return list(queryset.order_by('conta_bancaria', 'data_vencimento'))

    def gerar_remessas_por_escopo(
        self,
        parcela_ids: List[int],
        layout: str = None,
        usuario=None,
        transicionar_registrado: bool = False,
    ) -> Dict:
        """
        Gera remessas agrupando automaticamente as parcelas por conta_bancaria.
        Cada conta gera exatamente 1 arquivo de remessa (invariante CNAB — HU-23 RN-19).

        Args:
            parcela_ids: IDs das parcelas selecionadas
            layout: Layout CNAB forçado (CNAB_240/CNAB_400). Se None, usa o
                    layout_cnab configurado em cada conta (HU-23 RN-05).
            usuario: Quando informado, grava ArquivoRemessa.gerado_por (HU-23 RN-17).
            transicionar_registrado: Quando True, os boletos incluídos passam de
                    GERADO → REGISTRADO (HU-23 RN-14). Default False preserva o
                    comportamento da HU-16.

        Returns:
            dict com:
              - remessas_geradas: list de dicts com info das remessas criadas
              - erros: list de erros por conta
              - total_boletos: int
              - total_valor: Decimal
        """
        from financeiro.models import Parcela, StatusBoleto
        from collections import defaultdict

        # Buscar parcelas válidas — exclui apenas as já em remessas ativas
        # (inclui parcelas em remessas com ERRO, que podem ser re-incluídas)
        from financeiro.models import StatusArquivoRemessa, ItemRemessa
        parcelas = list(
            Parcela.objects.filter(
                pk__in=parcela_ids,
                status_boleto=StatusBoleto.GERADO,
                pago=False,
            ).exclude(
                # HU-23 RN-18: itens REJEITADO não bloqueiam reinclusão
                itens_remessa__arquivo_remessa__status__in=[
                    StatusArquivoRemessa.GERADO,
                    StatusArquivoRemessa.ENVIADO,
                    StatusArquivoRemessa.PROCESSADO,
                ],
                itens_remessa__status=ItemRemessa.Status.ATIVO,
            ).select_related('conta_bancaria', 'contrato').distinct()
        )

        if not parcelas:
            return {
                'remessas_geradas': [],
                'erros': ['Nenhuma parcela válida selecionada.'],
                'total_boletos': 0,
                'total_valor': Decimal('0.00'),
            }

        # Agrupar por conta_bancaria
        grupos: Dict = defaultdict(list)
        sem_conta = []
        for p in parcelas:
            if p.conta_bancaria:
                grupos[p.conta_bancaria].append(p)
            else:
                sem_conta.append(p)

        remessas_geradas = []
        erros = []

        if sem_conta:
            erros.append(
                f"{len(sem_conta)} parcela(s) sem conta bancária associada foram ignoradas."
            )

        # Throttle: evita 429 no BRCobranca ao processar múltiplas contas do mesmo banco
        # em sequência rápida. Garante ao menos MIN_INTERVAL segundos entre requisições
        # ao mesmo banco.
        _MIN_INTERVAL = 1.5  # segundos
        _ultimo_request_banco: Dict[str, float] = {}
        _total_contas = len(grupos)

        for _idx, (conta, lista_parcelas) in enumerate(grupos.items(), start=1):
            descricao_conta = getattr(conta, 'descricao', None) or str(conta)
            banco_key = getattr(conta, 'banco', '')
            logger.info(
                "[Remessa lote] processando %d/%d: conta=%s banco=%s parcelas=%d",
                _idx, _total_contas, descricao_conta, banco_key, len(lista_parcelas)
            )
            _agora = time.monotonic()
            _ultimo = _ultimo_request_banco.get(banco_key, 0.0)
            _espera = _MIN_INTERVAL - (_agora - _ultimo)
            if _espera > 0:
                logger.debug(
                    "[Remessa lote] throttle banco=%s — aguardando %.1fs", banco_key, _espera
                )
                time.sleep(_espera)

            # HU-23 RN-05: layout por conta quando não forçado
            layout_conta = layout or getattr(conta, 'layout_cnab', None) or 'CNAB_240'
            resultado = self.gerar_remessa(lista_parcelas, conta, layout_conta)
            _ultimo_request_banco[banco_key] = time.monotonic()

            if resultado.get('sucesso'):
                arq = resultado['arquivo_remessa']
                # HU-23 RN-17: auditoria de quem gerou
                if usuario is not None and getattr(arq, 'gerado_por_id', None) is None:
                    arq.gerado_por = usuario
                    arq.save(update_fields=['gerado_por'])
                # HU-23 RN-14: boletos incluídos passam a REGISTRADO
                if transicionar_registrado:
                    Parcela.objects.filter(
                        pk__in=[p.pk for p in lista_parcelas],
                        status_boleto=StatusBoleto.GERADO,
                    ).update(
                        status_boleto=StatusBoleto.REGISTRADO,
                        data_registro_boleto=timezone.now(),
                    )
                remessas_geradas.append({
                    'arquivo_remessa': arq,
                    'conta_bancaria': conta,
                    'quantidade_boletos': resultado['quantidade_boletos'],
                    'valor_total': resultado['valor_total'],
                    'numero_remessa': resultado['numero_remessa'],
                    'aviso': resultado.get('aviso', ''),
                })
            else:
                erros.append(
                    f"Conta {conta}: {resultado.get('erro', 'Erro desconhecido')}"
                )

        total_boletos = sum(r['quantidade_boletos'] for r in remessas_geradas)
        total_valor = sum(r['valor_total'] for r in remessas_geradas)

        return {
            'remessas_geradas': remessas_geradas,
            'erros': erros,
            'total_boletos': total_boletos,
            'total_valor': total_valor,
        }

    # =========================================================================
    # HU-23 — Painel de Remessa Mensal (escopos + elegibilidade)
    # =========================================================================

    def obter_boletos_elegiveis_painel(
        self,
        imobiliarias=None,
        conta_bancaria=None,
        imobiliaria_id=None,
        mes=None,
        ano=None,
        hoje=None,
    ) -> List:
        """
        HU-23: boletos elegíveis para remessa no painel da contadora.

        Reaproveita obter_boletos_sem_remessa() e aplica as regras da HU-23:
          - data_vencimento >= hoje              (RN-01)
          - conta com cobranca_registrada=True   (RN-16)
          - escopo às imobiliárias acessíveis     (RN-11/RN-21)
          - (opcional) competência mês/ano do vencimento
        """
        from datetime import date as _date
        hoje = hoje or _date.today()

        parcelas = self.obter_boletos_sem_remessa(
            conta_bancaria=conta_bancaria,
            imobiliaria_id=imobiliaria_id,
        )

        ids_imobs = None
        if imobiliarias is not None:
            if hasattr(imobiliarias, 'values_list'):
                ids_imobs = set(imobiliarias.values_list('id', flat=True))
            else:
                ids_imobs = {getattr(i, 'id', i) for i in imobiliarias}

        elegiveis = []
        for p in parcelas:
            conta = p.conta_bancaria
            if not conta:
                continue
            if not getattr(conta, 'cobranca_registrada', True):
                continue  # RN-16: registro online / sem registro → sem remessa
            if ids_imobs is not None and conta.imobiliaria_id not in ids_imobs:
                continue  # RN-11: fora do escopo do usuário
            if p.data_vencimento < hoje:
                continue  # RN-01: só presente/futuro
            if mes and ano and not (
                p.data_vencimento.month == int(mes) and p.data_vencimento.year == int(ano)
            ):
                continue  # competência selecionada
            elegiveis.append(p)
        return elegiveis

    def resolver_parcela_ids_por_escopo(
        self,
        escopo: str,
        imobiliarias=None,
        conta_bancaria_id=None,
        imobiliaria_id=None,
        parcela_id=None,
        mes=None,
        ano=None,
    ) -> Dict:
        """
        HU-23: resolve um escopo de geração para a lista de parcela_ids elegíveis,
        sempre respeitando o acesso do usuário (imobiliarias).

        Escopos: 'todos' | 'imobiliaria' | 'conta' | 'boleto'.

        Returns: {'parcela_ids': [...], 'erro': str|None}
        """
        from financeiro.models import Parcela, StatusBoleto, StatusArquivoRemessa, ItemRemessa
        from datetime import date as _date

        ids_imobs = None
        if imobiliarias is not None:
            if hasattr(imobiliarias, 'values_list'):
                ids_imobs = set(imobiliarias.values_list('id', flat=True))
            else:
                ids_imobs = {getattr(i, 'id', i) for i in imobiliarias}

        if escopo == 'boleto':
            if not parcela_id:
                return {'parcela_ids': [], 'erro': 'parcela_id é obrigatório no escopo "boleto".'}
            p = Parcela.objects.select_related('conta_bancaria', 'contrato').filter(pk=parcela_id).first()
            if not p:
                return {'parcela_ids': [], 'erro': 'Boleto não encontrado.'}
            if not p.conta_bancaria:
                return {'parcela_ids': [], 'erro': 'Boleto sem conta bancária associada.'}
            # CNAB é exclusivo do modo offline: barra tanto pelo provider atual
            # da conta quanto pelo provider que gerou o boleto (Parcela.provider).
            if (getattr(p.conta_bancaria, 'provider', 'pycobranca') in PROVIDERS_BOLETO_API
                    or (p.provider or '') in PROVIDERS_BOLETO_API):
                return {
                    'parcela_ids': [],
                    'erro': (
                        'Boleto de cobrança registrada (C6/Sicoob) não entra em remessa CNAB — '
                        'a baixa é conciliada automaticamente por evento do banco.'
                    ),
                }
            if ids_imobs is not None and p.conta_bancaria.imobiliaria_id not in ids_imobs:
                return {'parcela_ids': [], 'erro': 'Sem acesso a este boleto.'}
            if p.status_boleto != StatusBoleto.GERADO or p.pago:
                return {'parcela_ids': [], 'erro': 'Boleto não elegível (status ou já pago).'}
            if p.data_vencimento < _date.today():
                return {'parcela_ids': [], 'erro': 'Boleto não elegível: vencimento no passado.'}
            ja_em_remessa = p.itens_remessa.filter(
                arquivo_remessa__status__in=[
                    StatusArquivoRemessa.GERADO,
                    StatusArquivoRemessa.ENVIADO,
                    StatusArquivoRemessa.PROCESSADO,
                ],
                # HU-23 RN-18: item REJEITADO não bloqueia reinclusão (igual ao lote)
                status=ItemRemessa.Status.ATIVO,
            ).exists()
            if ja_em_remessa:
                return {'parcela_ids': [], 'erro': 'Boleto já está em uma remessa ativa.'}
            return {'parcela_ids': [p.pk], 'erro': None}

        # Escopos agregados: todos / imobiliaria / conta
        kwargs = {'imobiliarias': imobiliarias, 'mes': mes, 'ano': ano}
        if escopo == 'conta':
            if not conta_bancaria_id:
                return {'parcela_ids': [], 'erro': 'conta_bancaria_id é obrigatório no escopo "conta".'}
            from core.models import ContaBancaria
            conta = ContaBancaria.objects.filter(pk=conta_bancaria_id).first()
            if not conta:
                return {'parcela_ids': [], 'erro': 'Conta bancária não encontrada.'}
            if ids_imobs is not None and conta.imobiliaria_id not in ids_imobs:
                return {'parcela_ids': [], 'erro': 'Sem acesso a esta conta bancária.'}
            kwargs['conta_bancaria'] = conta
        elif escopo == 'imobiliaria':
            if not imobiliaria_id:
                return {'parcela_ids': [], 'erro': 'imobiliaria_id é obrigatório no escopo "imobiliaria".'}
            if ids_imobs is not None and int(imobiliaria_id) not in ids_imobs:
                return {'parcela_ids': [], 'erro': 'Sem acesso a esta imobiliária.'}
            kwargs['imobiliaria_id'] = imobiliaria_id
        elif escopo != 'todos':
            return {'parcela_ids': [], 'erro': f'Escopo inválido: {escopo}'}

        elegiveis = self.obter_boletos_elegiveis_painel(**kwargs)
        return {'parcela_ids': [p.pk for p in elegiveis], 'erro': None}

    @staticmethod
    def _dias_uteis_ate(inicio, fim) -> int:
        """Conta dias úteis (seg–sex) entre `inicio` (excl.) e `fim` (incl.)."""
        from datetime import timedelta
        if fim <= inicio:
            return 0
        dias = 0
        d = inicio
        while d < fim:
            d += timedelta(days=1)
            if d.weekday() < 5:  # 0=seg ... 4=sex
                dias += 1
        return dias

    def validar_boletos_para_remessa(self, parcelas, lead_time_dias_uteis: int = 1, hoje=None) -> Dict:
        """
        HU-23 (CT-21 / RN-15): validação determinística pré-geração.

        Detecta inconsistências antes de gerar a remessa, sem depender de IA:
          - nosso_numero ausente
          - valor zerado/negativo
          - sacado com documento (CPF/CNPJ) inválido
          - endereço do sacado incompleto (sem CEP ou logradouro)
          - vencimento muito próximo (< lead_time dias úteis) — RN-15

        Returns: {'alertas': [...], 'total_alertas': int, 'por_tipo': {tipo: n}}
        """
        from datetime import date as _date
        from django.core.exceptions import ValidationError
        from core.validators import validar_cpf_cnpj
        from collections import Counter

        hoje = hoje or _date.today()
        alertas = []

        for p in parcelas:
            contrato = getattr(p, 'contrato', None)
            comprador = getattr(contrato, 'comprador', None) if contrato else None
            ref = {
                'parcela_id': p.pk,
                'numero_parcela': p.numero_parcela,
                'comprador': getattr(comprador, 'nome', '') if comprador else '',
                'contrato': getattr(contrato, 'numero_contrato', '') if contrato else '',
            }

            def _alerta(tipo, msg, sev='warning'):
                alertas.append({**ref, 'tipo': tipo, 'severidade': sev, 'mensagem': msg})

            if not (p.nosso_numero or '').strip():
                _alerta('sem_nosso_numero', 'Boleto sem nosso número — será ignorado na remessa.', 'erro')

            valor = p.valor_boleto or p.valor_atual or Decimal('0')
            if valor <= 0:
                _alerta('valor_invalido', 'Valor do boleto zerado ou negativo.', 'erro')

            if comprador is not None:
                doc = (comprador.cnpj or comprador.cpf or '').strip()
                if not doc:
                    _alerta('documento_ausente', 'Sacado sem CPF/CNPJ cadastrado.')
                else:
                    try:
                        validar_cpf_cnpj(doc)
                    except ValidationError:
                        _alerta('documento_invalido', f'CPF/CNPJ do sacado inválido ({doc}).')
                cep = (getattr(comprador, 'cep', '') or '').strip()
                logr = (getattr(comprador, 'logradouro', '') or getattr(comprador, 'endereco', '') or '').strip()
                if not cep or not logr:
                    _alerta('endereco_incompleto', 'Endereço do sacado incompleto (sem CEP ou logradouro).')

            dias = self._dias_uteis_ate(hoje, p.data_vencimento)
            if dias < lead_time_dias_uteis:
                _alerta(
                    'vencimento_proximo',
                    f'Vencimento muito próximo ({p.data_vencimento:%d/%m}) — pode não registrar a tempo.',
                )

        por_tipo = dict(Counter(a['tipo'] for a in alertas))
        return {'alertas': alertas, 'total_alertas': len(alertas), 'por_tipo': por_tipo}


# ---------------------------------------------------------------------------
# D16 — conciliação manual de registro de retorno com nosso número ambíguo
# ---------------------------------------------------------------------------

def atualizar_totais_retorno(arquivo, *, total_registros=None) -> dict:
    """
    Recalcula, pelos registros gravados, os totais e o status do arquivo de
    retorno com a mesma contagem do painel e da lista (retorno_situacao).

    - processados: ocorrências aplicadas aos boletos;
    - erro: registros não aplicados (boleto não encontrado, falha, aguardando
      escolha do boleto) e registros do arquivo que nem viraram item;
    - registros já aplicados antes (repetidos ou anteriores à situação do
      boleto) não contam como erro;
    - status: PROCESSADO sem erro, PROCESSADO_PARCIAL com erro e algo
      processado, ERRO sem nada processado.
    """
    from financeiro.models import StatusArquivoRetorno
    from .retorno_situacao import contar_situacoes

    c = contar_situacoes(arquivo.itens.all())
    if total_registros is not None:
        arquivo.total_registros = total_registros
    arquivo.registros_processados = c['aplicados']
    registros_sem_item = max(0, arquivo.total_registros - c['total'])
    arquivo.registros_erro = c['erros'] + registros_sem_item
    arquivo.valor_total_pago = c['valor_recebido']
    if arquivo.registros_erro == 0:
        arquivo.status = StatusArquivoRetorno.PROCESSADO
    elif arquivo.registros_processados > 0:
        arquivo.status = StatusArquivoRetorno.PROCESSADO_PARCIAL
    else:
        arquivo.status = StatusArquivoRetorno.ERRO
    arquivo.save()
    return {
        'registros_processados': arquivo.registros_processados,
        'registros_erro': arquivo.registros_erro,
        'valor_total_pago': arquivo.valor_total_pago,
        'status': arquivo.status,
    }


class ConciliacaoRetornoErro(Exception):
    """A escolha manual do boleto não pôde ser aplicada (nada foi gravado)."""


def conciliar_item_retorno_manual(*, item_id: int, parcela_id: int, usuario, ip=None):
    """
    Aplica a ocorrência de um registro de retorno ambíguo (D16) só no boleto
    escolhido pelo operador, pelo mesmo caminho do processamento automático,
    e grava a escolha em LogAuditoria — tudo numa única transação.

    O chamador já garantiu o escopo do usuário (item e parcela da imobiliária
    dele). O item é travado: uma segunda confirmação (clique duplo, outra aba)
    encontra o item já conciliado e não altera nada.
    Levanta ConciliacaoRetornoErro quando a escolha não pode ser aplicada.
    """
    from core.models import LogAuditoria
    from financeiro.models import (
        ArquivoRetorno, ItemRetorno, Parcela, StatusArquivoRetorno,
    )

    with transaction.atomic():
        item = (ItemRetorno.objects.select_for_update()
                .select_related('arquivo_retorno__conta_bancaria')
                .get(pk=item_id))
        if item.processado or not item.aguardando_conciliacao:
            raise ConciliacaoRetornoErro('Este registro já foi conciliado. Nada foi alterado.')

        arquivo = ArquivoRetorno.objects.select_for_update().get(pk=item.arquivo_retorno_id)
        candidatos = list(item.parcelas_candidatas.order_by('pk').values_list('pk', flat=True))
        if parcela_id not in candidatos:
            raise ConciliacaoRetornoErro('Escolha um dos boletos candidatos deste registro.')
        parcela = (Parcela.objects.select_for_update()
                   .get(pk=parcela_id, conta_bancaria_id=arquivo.conta_bancaria_id))
        if item.tipo_ocorrencia == 'LIQUIDACAO' and parcela.pago:
            raise ConciliacaoRetornoErro(
                'O boleto escolhido já está pago. Escolha outro boleto ou registre o caso '
                'pela tela da parcela. Nada foi alterado.')

        mensagem_anterior = item.erro_processamento
        item.parcela = parcela
        item.aguardando_conciliacao = False
        item.erro_processamento = ''
        item.save(update_fields=['parcela', 'aguardando_conciliacao', 'erro_processamento', 'atualizado_em'])
        if not item.processar_baixa():
            raise ConciliacaoRetornoErro(
                f'Não foi possível aplicar a ocorrência ao boleto escolhido: '
                f'{item.erro_processamento or "erro desconhecido"}. Nada foi alterado.')

        atualizar_totais_retorno(arquivo)

        contrato = parcela.contrato
        LogAuditoria.objects.create(
            usuario=usuario if getattr(usuario, 'is_authenticated', False) else None,
            acao='CNAB_RETORNO',
            entidade='Parcela',
            entidade_pk=parcela.pk,
            ip_address=ip or None,
            descricao=(
                f'Conciliação manual de retorno CNAB: ocorrência '
                f'{item.codigo_ocorrencia} ({item.get_tipo_ocorrencia_display()}) do nosso número '
                f'{item.nosso_numero}, arquivo {arquivo.nome_arquivo}, aplicada na parcela '
                f'{parcela.numero_parcela} do contrato {contrato.numero_contrato}, escolhida entre '
                f'{len(candidatos)} boletos com o mesmo nosso número. '
                f'Candidatos (ids): {candidatos}.'
            ),
            dados={
                'item_retorno': item.pk,
                'arquivo_retorno': arquivo.pk,
                'nosso_numero': item.nosso_numero,
                'codigo_ocorrencia': item.codigo_ocorrencia,
                'tipo_ocorrencia': item.tipo_ocorrencia,
                'parcela_escolhida': parcela.pk,
                'candidatos': candidatos,
                'mensagem_divergencia': mensagem_anterior,
            },
        )
    return item
