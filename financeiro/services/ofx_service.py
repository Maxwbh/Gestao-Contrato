"""
Serviço de Importação de Extrato OFX para Quitação de Parcelas.

O formato OFX (Open Financial Exchange) é o padrão de exportação de extratos
dos principais bancos brasileiros (BB, Bradesco, Itaú, Caixa, Santander, etc.).

Fluxo:
  1. Usuário exporta extrato OFX do internet banking
  2. Faz upload via /financeiro/cnab/ofx/upload/
  3. Sistema parseia o arquivo via BRCobrança e reconcilia transações com parcelas
  4. Parcelas identificadas são marcadas como pagas
  5. Relatório exibido: reconciliadas / não reconciliadas

Estratégia de reconciliação (em ordem de prioridade):
  P1a — nosso_número extraído via BRCobrança (bank-specific) na parcela
  P1b — nosso_número (ou nosso_número formatado) igual a um termo do MEMO
  P2  — número do contrato mencionado no MEMO
  P3  — valor ±R$0,10 + data de vencimento no mesmo mês

  Não há baixa por valor sem restrição de data. Em cada passo, mais de uma
  parcela candidata é empate (HU-10 RN-03): a transação não é conciliada e
  volta no resultado como AMBIGUA, com os candidatos, para revisão manual.
  Transação cujo FITID já foi importado volta como DUPLICADA.

Parse:
  POST /api/ofx/parse no boleto_cnab_api (gem Ruby `ofx`, OFX v1/v2, bank-specific)
  Se a API estiver indisponível, RuntimeError é levantado.
"""
import io
import logging
import re
from datetime import date
from decimal import Decimal, InvalidOperation

import requests

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# OFXTransaction
# ---------------------------------------------------------------------------

class OFXTransaction:
    """Representa uma transação do extrato OFX."""

    def __init__(self):
        self.tipo: str = ''           # CREDIT, DEBIT, etc.
        self.data: date | None = None
        self.valor: Decimal = Decimal('0')
        self.fitid: str = ''          # identificador único da transação
        self.numero_cheque: str = ''
        self.memo: str = ''
        self.banco_pagador: str = ''
        # Preenchido quando o parse é feito via BRCobrança (extração bank-specific)
        self.nosso_numero_extraido: str | None = None

    def __repr__(self):
        return f"<OFXTransaction {self.fitid} {self.data} {self.valor} '{self.memo[:30]}'>"


# ---------------------------------------------------------------------------
# Parse via BRCobrança API (primário — usa gem Ruby `ofx`)
# ---------------------------------------------------------------------------

def _parse_via_brcobranca(content: bytes, brcobranca_url: str) -> list[OFXTransaction] | None:
    """
    Parseia arquivo OFX usando POST /api/ofx/parse no boleto_cnab_api.

    Vantagens vs parser Python:
    - Suporte completo a OFX v1 (SGML) e v2 (XML)
    - Detecção de encoding robusta (UTF-8 e Latin-1)
    - `nosso_numero_extraido`: extração bank-specific por banco (Sicoob, Itaú, BB...)

    Retorna lista de OFXTransaction (com nosso_numero_extraido preenchido) ou
    None em caso de falha (timeout, API indisponível, resposta inválida).
    """
    url = f'{brcobranca_url}/api/ofx/parse'
    try:
        resp = requests.post(
            url,
            files={'file': ('extrato.ofx', io.BytesIO(content), 'application/octet-stream')},
            data={'somente_creditos': 'false'},
            timeout=15,
        )
    except requests.exceptions.ConnectionError:
        logger.warning(
            'OFX BRCobrança: serviço indisponível em %s — verifique o container/serviço',
            brcobranca_url
        )
        return None
    except requests.exceptions.Timeout:
        logger.warning('OFX BRCobrança: timeout em %s', brcobranca_url)
        return None
    except Exception as e:
        logger.warning('OFX BRCobrança: erro inesperado — %s', e)
        return None

    if resp.status_code not in (200, 201):
        logger.warning('OFX BRCobrança: status %s — resposta: %s', resp.status_code, resp.text[:200])
        return None

    try:
        dados = resp.json()
    except Exception:
        logger.warning('OFX BRCobrança: resposta não é JSON — %s', resp.text[:200])
        return None

    transacoes_raw = dados.get('transacoes') or []
    transacoes: list[OFXTransaction] = []
    for item in transacoes_raw:
        tx = OFXTransaction()
        tx.fitid = str(item.get('fitid') or '')
        tx.tipo = str(item.get('tipo') or '').upper()
        tx.memo = str(item.get('memo') or item.get('name') or '')
        tx.numero_cheque = str(item.get('checknum') or '')
        tx.nosso_numero_extraido = item.get('nosso_numero_extraido') or None

        data_str = item.get('data') or ''
        if data_str:
            try:
                parts = data_str.split('-')
                tx.data = date(int(parts[0]), int(parts[1]), int(parts[2]))
            except (ValueError, IndexError):
                pass

        valor_raw = item.get('valor')
        try:
            tx.valor = Decimal(str(valor_raw)) if valor_raw is not None else Decimal('0')
        except InvalidOperation:
            tx.valor = Decimal('0')

        # Débitos ficam negativos internamente (BRCobrança retorna valor absoluto + tipo)
        if tx.tipo == 'DEBIT':
            tx.valor = -abs(tx.valor)

        if tx.valor == Decimal('0') and tx.data is None:
            continue  # pular transação sem dados essenciais

        transacoes.append(tx)

    logger.info('OFX BRCobrança: %d transações parseadas', len(transacoes))
    return transacoes


# ---------------------------------------------------------------------------
# Reconciliação OFX → Parcelas
# ---------------------------------------------------------------------------

class OFXReconciliacao:
    """Resultado de reconciliação de 1 transação OFX com uma Parcela."""

    def __init__(self, transacao: OFXTransaction,
                 parcela=None, confianca: str = '', motivo: str = ''):
        self.transacao = transacao
        self.parcela = parcela
        # 'ALTA', 'MEDIA' (conciliada) | 'NAO_ENCONTRADA', 'AMBIGUA',
        # 'DUPLICADA', 'ERRO' (não conciliada)
        self.confianca = confianca
        self.motivo = motivo
        self.candidatos: list[int] = []  # pks das parcelas em empate (AMBIGUA)

    @property
    def reconciliada(self) -> bool:
        return self.parcela is not None and self.confianca in CONFIANCAS_CONCILIADAS


CONFIANCAS_CONCILIADAS = ('ALTA', 'MEDIA')


def _normalizar_nosso_numero(valor: str) -> str:
    """Mantém só letras e dígitos, em maiúsculas (ex.: '00001234-5' → '000012345')."""
    return re.sub(r'[^0-9A-Za-z]', '', valor or '').upper()


def _termos_memo(memo: str) -> set[str]:
    """Termos do MEMO normalizados, preservando '.', '-' e '/' dentro do termo."""
    termos = re.findall(r'[0-9A-Za-z][0-9A-Za-z./-]*', memo or '')
    return {t for t in (_normalizar_nosso_numero(x) for x in termos) if t}


class OFXService:
    """
    Serviço de reconciliação OFX.

    Recebe conteúdo do arquivo OFX e tenta casar cada crédito
    com uma parcela não paga do sistema.

    Parse: POST /api/ofx/parse no boleto_cnab_api (obrigatório).
    Se a API estiver indisponível, RuntimeError é levantado.
    """

    # Tolerância em R$ para match de valor
    TOLERANCIA_VALOR = Decimal('0.10')

    def __init__(self, imobiliaria=None, contrato=None, brcobranca_url=None):
        """
        Args:
            imobiliaria: filtrar parcelas por imobiliária (opcional)
            contrato: filtrar parcelas de um contrato específico (opcional)
            brcobranca_url: URL da API BRCobrança (padrão: settings.BRCOBRANCA_URL)
        """
        from django.conf import settings
        self.imobiliaria = imobiliaria
        self.contrato = contrato
        self.brcobranca_url = brcobranca_url or getattr(
            settings, 'BRCOBRANCA_URL', 'http://localhost:9292'
        )

    def processar(self, ofx_content: str | bytes) -> dict:
        """
        Parseia OFX via BRCobrança e reconcilia transações com parcelas não pagas.
        Levanta RuntimeError se a API BRCobrança estiver indisponível.

        Returns:
            {
                'total_transacoes': int,
                'reconciliadas': int,
                'nao_reconciliadas': int,
                'ambiguas': int,   # empates (RN-03), incluídos em nao_reconciliadas
                'resultados': list[OFXReconciliacao],
                'parcelas_quitadas': list[Parcela],
                'parser': 'pycobranca',
            }
        """
        from financeiro.models import HistoricoPagamento, Parcela, TipoParcela

        # Garantir bytes para BRCobrança (multipart upload)
        content_bytes = (
            ofx_content if isinstance(ofx_content, bytes)
            else ofx_content.encode('utf-8')
        )

        transacoes = _parse_via_brcobranca(content_bytes, self.brcobranca_url)
        if transacoes is None:
            logger.error(
                "[OFX] API BRCobrança indisponível em %s\n"
                "  → Verifique se o container/serviço BRCobrança está rodando.",
                self.brcobranca_url,
            )
            raise RuntimeError(
                'Não foi possível processar o arquivo OFX: API BRCobrança indisponível. '
                'Verifique os logs do servidor.'
            )
        parser_usado = 'pycobranca'
        if not transacoes:
            return {
                'total_transacoes': 0,
                'reconciliadas': 0,
                'nao_reconciliadas': 0,
                'ambiguas': 0,
                'resultados': [],
                'parcelas_quitadas': [],
                'parser': parser_usado,
            }

        # Carregar parcelas não pagas em memória (para evitar N+1)
        qs = Parcela.objects.filter(pago=False, tipo_parcela=TipoParcela.NORMAL).select_related(
            'contrato', 'contrato__comprador', 'contrato__imobiliaria'
        )
        if self.imobiliaria:
            qs = qs.filter(contrato__imobiliaria=self.imobiliaria)
        if self.contrato:
            qs = qs.filter(contrato=self.contrato)

        parcelas_abertas = list(qs)
        parcelas_usadas: set = set()  # pks já reconciliados

        resultados = []
        parcelas_quitadas = []

        for tx in transacoes:
            # Apenas créditos (valores > 0) — pagamentos recebidos
            if tx.valor <= 0:
                resultados.append(OFXReconciliacao(
                    tx, confianca='NAO_ENCONTRADA',
                    motivo='Débito ignorado'
                ))
                continue

            # Deduplicação (RN-01): FITID já importado não gera nova baixa
            # nem conta como parcela quitada.
            if tx.fitid and HistoricoPagamento.objects.filter(fitid_ofx=tx.fitid).exists():
                resultados.append(OFXReconciliacao(
                    tx, confianca='DUPLICADA',
                    motivo=f'FITID {tx.fitid} já importado — transação ignorada'
                ))
                continue

            rec = self._reconciliar(tx, parcelas_abertas, parcelas_usadas)
            resultados.append(rec)

            if rec.reconciliada:
                erro = self._quitar(rec.parcela, tx)
                if erro:
                    rec.confianca = 'ERRO'
                    rec.motivo = f'Falha ao dar baixa na parcela: {erro}'
                    continue
                parcelas_usadas.add(rec.parcela.pk)
                parcelas_quitadas.append(rec.parcela)

        rec_count = sum(1 for r in resultados if r.reconciliada)
        return {
            'total_transacoes': len(transacoes),
            'reconciliadas': rec_count,
            'nao_reconciliadas': len(transacoes) - rec_count,
            'ambiguas': sum(1 for r in resultados if r.confianca == 'AMBIGUA'),
            'resultados': resultados,
            'parcelas_quitadas': parcelas_quitadas,
            'parser': parser_usado,
        }

    def _reconciliar(self, tx: OFXTransaction, parcelas: list,
                     usadas: set) -> OFXReconciliacao:
        """
        Tenta casar a transação com uma parcela, passo a passo.

        O primeiro passo que encontra candidatos decide: um único candidato
        concilia; mais de um é empate (RN-03) e a transação volta como AMBIGUA,
        sem baixa e sem descer para os passos seguintes.
        """
        disponiveis = [p for p in parcelas if p.pk not in usadas]

        def decidir(candidatos, confianca, motivo):
            if len(candidatos) == 1:
                return OFXReconciliacao(tx, candidatos[0], confianca, motivo(candidatos[0]))
            rec = OFXReconciliacao(
                tx, confianca='AMBIGUA',
                motivo=(f'{len(candidatos)} parcelas candidatas ({motivo(None)}) — '
                        'conciliação manual necessária'),
            )
            rec.candidatos = [p.pk for p in candidatos]
            return rec

        # P1a — nosso_número extraído via BRCobrança (bank-specific, mais preciso)
        if tx.nosso_numero_extraido:
            cands = [p for p in disponiveis
                     if p.nosso_numero and p.nosso_numero == tx.nosso_numero_extraido]
            if cands:
                return decidir(cands, 'ALTA', lambda p: (
                    f'nosso_número {p.nosso_numero} extraído via BRCobrança' if p
                    else f'nosso_número {tx.nosso_numero_extraido}'))

        # P1b — nosso_número (ou formatado) igual a um termo do MEMO
        termos = _termos_memo(tx.memo)
        if termos:
            cands = [
                p for p in disponiveis
                if ({_normalizar_nosso_numero(p.nosso_numero),
                     _normalizar_nosso_numero(p.nosso_numero_formatado)} - {''}) & termos
            ]
            if cands:
                return decidir(cands, 'ALTA', lambda p: (
                    f'nosso_número {p.nosso_numero_formatado or p.nosso_numero} encontrado no MEMO'
                    if p else 'nosso_número encontrado no MEMO'))

        # P2 — número do contrato no MEMO
        if tx.memo:
            memo = tx.memo.upper()
            cands = [p for p in disponiveis
                     if p.contrato.numero_contrato and p.contrato.numero_contrato.upper() in memo]
            if cands:
                return decidir(cands, 'ALTA', lambda p: (
                    f'contrato {p.contrato.numero_contrato} encontrado no MEMO' if p
                    else 'número de contrato encontrado no MEMO'))

        # P3 — valor ±tolerância + mesmo mês de vencimento (não há passo por
        # valor sem restrição de data)
        if tx.data:
            cands = [
                p for p in disponiveis
                if abs(tx.valor - p.valor_atual) <= self.TOLERANCIA_VALOR
                and p.data_vencimento
                and p.data_vencimento.year == tx.data.year
                and p.data_vencimento.month == tx.data.month
            ]
            if cands:
                return decidir(cands, 'MEDIA', lambda p: (
                    f'valor R${tx.valor} ≈ R${p.valor_atual} no mesmo mês {tx.data:%m/%Y}' if p
                    else f'valor R${tx.valor} no mês {tx.data:%m/%Y}'))

        return OFXReconciliacao(tx, confianca='NAO_ENCONTRADA',
                                motivo='Nenhuma parcela correspondente encontrada')

    def _quitar(self, parcela, tx: OFXTransaction) -> str | None:
        """
        Marca a parcela como paga com os dados da transação OFX e cria
        HistoricoPagamento, numa única transação de banco.

        Returns: None em caso de sucesso, ou a mensagem de erro (a baixa é
        desfeita por inteiro e o erro vai para o resultado).
        """
        from django.db import transaction
        from financeiro.models import HistoricoPagamento

        try:
            data_pgto = tx.data or date.today()
            obs = f'Quitado via OFX — FITID: {tx.fitid} — {tx.memo[:100] if tx.memo else ""}'

            with transaction.atomic():
                parcela.registrar_pagamento(
                    valor_pago=tx.valor,
                    data_pagamento=data_pgto,
                    observacoes=obs,
                )

                # Criar registro de histórico com rastreamento de origem
                HistoricoPagamento.objects.create(
                    parcela=parcela,
                    data_pagamento=data_pgto,
                    valor_pago=tx.valor,
                    valor_parcela=parcela.valor_atual,
                    valor_juros=parcela.valor_juros or 0,
                    valor_multa=parcela.valor_multa or 0,
                    forma_pagamento='TRANSFERENCIA',
                    observacoes=obs,
                    origem_pagamento='OFX',
                    fitid_ofx=tx.fitid or '',
                )
        except Exception as e:
            logger.exception('OFX: erro ao quitar parcela pk=%s (FITID %s)', parcela.pk, tx.fitid)
            parcela.refresh_from_db()
            return str(e) or e.__class__.__name__
        return None


# ---------------------------------------------------------------------------
# Funções de utilidade para views
# ---------------------------------------------------------------------------

def processar_ofx_upload(arquivo_content: bytes,
                         imobiliaria=None,
                         contrato=None,
                         dry_run: bool = False) -> dict:
    """
    Ponto de entrada para processar arquivo OFX enviado pelo usuário.

    Args:
        arquivo_content: bytes do arquivo .ofx
        imobiliaria: filtrar por imobiliária
        contrato: filtrar por contrato
        dry_run: se True, não quita as parcelas (apenas simula)

    Returns: resultado do processamento (ver OFXService.processar)
    """
    service = OFXService(imobiliaria=imobiliaria, contrato=contrato)

    if dry_run:
        from django.conf import settings
        brcobranca_url = getattr(settings, 'BRCOBRANCA_URL', 'http://localhost:9292')
        transacoes = _parse_via_brcobranca(arquivo_content, brcobranca_url)
        if transacoes is None:
            raise RuntimeError(
                'Não foi possível processar o arquivo OFX: API BRCobrança indisponível. '
                'Verifique os logs do servidor.'
            )
        return {
            'dry_run': True,
            'total_transacoes': len(transacoes),
            'transacoes': [
                {
                    'fitid': t.fitid,
                    'data': str(t.data),
                    'valor': str(t.valor),
                    'memo': t.memo,
                }
                for t in transacoes
            ],
        }

    return service.processar(arquivo_content)
