"""
Serviço de Importação de Extrato OFX para Quitação de Parcelas.

O formato OFX (Open Financial Exchange) é o padrão de exportação de extratos
dos principais bancos brasileiros (BB, Bradesco, Itaú, Caixa, Santander, etc.).

Fluxo:
  1. Usuário exporta extrato OFX do internet banking
  2. Faz upload via /financeiro/cnab/ofx/upload/
  3. Sistema parseia o arquivo via BRCobrança e reconcilia transações com parcelas
  4. Parcelas identificadas com segurança são marcadas como pagas
  5. Relatório exibido; o operador escolhe a parcela das transações que
     ficaram sugeridas, ambíguas ou pendentes (escolha manual, D05)

Critérios de identificação (HU-10, decisões D04 e D05), em ordem:
  1 — nosso número único e valor compatível ............ baixa automática
  2 — contrato no MEMO, valor e vencimento compatíveis
      com uma única parcela ............................. baixa automática
  3 — valor com tolerância de R$ 0,10 e vencimento em
      ±5 dias corridos do crédito, uma única parcela .... só sugere (SUGERIDA)
  4 — mais de uma parcela candidata ..................... escolha manual (AMBIGUA)
  5 — nenhuma candidata ................................. pendente (NAO_ENCONTRADA)

  A janela de ±5 dias corridos vale para a identificação por valor e data
  (critérios 2 e 3); o nosso número segue regra própria. Nunca se escolhe
  automaticamente a parcela mais antiga. "Valor compatível" (critérios 1 e 2)
  é o valor da parcela, admitidos a tolerância de R$ 0,10 e os juros e a multa
  do contrato até a data do crédito.

  Transação cujo FITID já foi importado na mesma imobiliária volta como
  DUPLICADA. Nosso número de parcela já paga volta como JA_PAGA, sem descer
  para os critérios por valor (evita baixar outra parcela com o mesmo crédito).

Parse:
  POST /api/ofx/parse no boleto_cnab_api (gem Ruby `ofx`, OFX v1/v2, bank-specific)
  Se a API estiver indisponível, RuntimeError é levantado.
"""
import io
import logging
import re
from datetime import date, timedelta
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

# Critérios 1 e 2: baixa automática.
CONFIANCAS_CONCILIADAS = ('ALTA', 'MEDIA')

# Situações em que o operador pode escolher a parcela na tela de resultado
# (critérios 3, 4 e 5, nosso número de parcela já paga e falha na baixa).
SITUACOES_ESCOLHA_MANUAL = ('SUGERIDA', 'AMBIGUA', 'NAO_ENCONTRADA', 'JA_PAGA', 'ERRO')

# D04: janela de comparação entre o vencimento e a data do crédito.
JANELA_DIAS = 5
TOLERANCIA_VALOR = Decimal('0.10')


class OFXReconciliacao:
    """Resultado da identificação de 1 transação OFX."""

    def __init__(self, transacao: OFXTransaction,
                 parcela=None, confianca: str = '', motivo: str = '',
                 criterio: int | None = None, candidatas=None):
        self.transacao = transacao
        self.parcela = parcela
        # 'ALTA' (critério 1), 'MEDIA' (critério 2) → conciliada;
        # 'SUGERIDA' (3), 'AMBIGUA' (4), 'NAO_ENCONTRADA' (5), 'JA_PAGA',
        # 'DUPLICADA', 'ERRO' → não conciliada
        self.confianca = confianca
        self.motivo = motivo
        self.criterio = criterio
        # Parcelas sugeridas (SUGERIDA) ou em empate (AMBIGUA)
        self.parcelas_candidatas = list(candidatas or [])
        # Simulação: a baixa seria feita, mas nada foi gravado
        self.simulada = False

    @property
    def candidatos(self) -> list[int]:
        return [p.pk for p in self.parcelas_candidatas]

    @property
    def reconciliada(self) -> bool:
        return self.parcela is not None and self.confianca in CONFIANCAS_CONCILIADAS


def _normalizar_nosso_numero(valor: str) -> str:
    """Mantém só letras e dígitos, em maiúsculas (ex.: '00001234-5' → '000012345')."""
    return re.sub(r'[^0-9A-Za-z]', '', valor or '').upper()


def _termos_brutos_memo(memo: str) -> set[str]:
    """Termos do MEMO como aparecem, preservando '.', '-' e '/' dentro do termo."""
    return set(re.findall(r'[0-9A-Za-z][0-9A-Za-z./-]*', memo or ''))


def _termos_memo(memo: str) -> set[str]:
    """Termos do MEMO normalizados."""
    return {t for t in (_normalizar_nosso_numero(x) for x in _termos_brutos_memo(memo)) if t}


def _nosso_numero_no_memo(parcela, termos: set[str]) -> bool:
    return bool(({_normalizar_nosso_numero(parcela.nosso_numero),
                  _normalizar_nosso_numero(parcela.nosso_numero_formatado)} - {''}) & termos)


def _na_janela(parcela, data_credito) -> bool:
    """Vencimento em até ±JANELA_DIAS dias corridos da data do crédito (D04)."""
    return bool(parcela.data_vencimento and data_credito
                and abs((parcela.data_vencimento - data_credito).days) <= JANELA_DIAS)


def _valor_na_tolerancia(valor, parcela) -> bool:
    return abs(valor - parcela.valor_atual) <= TOLERANCIA_VALOR


def _valor_compativel(valor, parcela, data_credito) -> bool:
    """
    Valor compatível (critérios 1 e 2): o valor da parcela, com a tolerância de
    R$ 0,10, admitidos os juros e a multa do contrato até a data do crédito.
    """
    base = parcela.valor_atual
    if valor < base - TOLERANCIA_VALOR:
        return False
    teto = base
    if data_credito and parcela.data_vencimento and data_credito > parcela.data_vencimento:
        juros, multa = parcela.calcular_juros_multa(data_credito)
        teto += (juros or 0) + (multa or 0)
    return valor <= teto + TOLERANCIA_VALOR


def _imobiliaria_id_do_escopo(imobiliaria=None, contrato=None):
    if imobiliaria is not None:
        return imobiliaria.pk
    if contrato is not None:
        return contrato.imobiliaria_id
    return None


def fitid_ja_importado(fitid: str, imobiliaria_id) -> bool:
    """
    FITID já usado numa baixa da mesma imobiliária.

    O FITID é único por conta no arquivo do banco, não no sistema inteiro: a
    verificação fica restrita à imobiliária, para que o crédito legítimo de um
    cliente não seja recusado (nem revele) a importação de outro.
    """
    from financeiro.models import HistoricoPagamento
    if not fitid:
        return False
    qs = HistoricoPagamento.objects.filter(fitid_ofx=fitid)
    if imobiliaria_id is not None:
        qs = qs.filter(parcela__contrato__imobiliaria_id=imobiliaria_id)
    return qs.exists()


def _brl(valor) -> str:
    texto = f'{Decimal(valor):,.2f}'
    return 'R$ ' + texto.replace(',', '_').replace('.', ',').replace('_', '.')


def _descricao_parcela(p) -> str:
    total = getattr(p.contrato, 'numero_parcelas', None)
    numero = f'{p.numero_parcela}/{total}' if total else str(p.numero_parcela)
    return f'contrato {p.contrato.numero_contrato}, parcela {numero}'


def _baixar_parcela_ofx(parcela, tx: OFXTransaction, observacoes: str = '') -> None:
    """
    Baixa a parcela com os dados do crédito e grava o histórico com o FITID,
    numa única transação de banco. Levanta exceção em caso de falha (nada fica
    gravado). É o mesmo caminho da baixa automática e da escolha manual.
    """
    from django.db import transaction
    from financeiro.models import HistoricoPagamento

    data_pgto = tx.data or date.today()
    obs = observacoes or (
        f'Quitado via OFX — FITID: {tx.fitid} — {tx.memo[:100] if tx.memo else ""}'
    )
    with transaction.atomic():
        parcela.registrar_pagamento(
            valor_pago=tx.valor,
            data_pagamento=data_pgto,
            observacoes=obs,
        )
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


class OFXService:
    """
    Serviço de reconciliação OFX.

    Recebe conteúdo do arquivo OFX e tenta casar cada crédito
    com uma parcela não paga do sistema.

    Parse: POST /api/ofx/parse no boleto_cnab_api (obrigatório).
    Se a API estiver indisponível, RuntimeError é levantado.
    """

    # Tolerância em R$ para match de valor
    TOLERANCIA_VALOR = TOLERANCIA_VALOR
    JANELA_DIAS = JANELA_DIAS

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

    def _parcelas_escopo(self):
        from financeiro.models import Parcela, TipoParcela
        qs = Parcela.objects.filter(tipo_parcela=TipoParcela.NORMAL)
        if self.imobiliaria:
            qs = qs.filter(contrato__imobiliaria=self.imobiliaria)
        if self.contrato:
            qs = qs.filter(contrato=self.contrato)
        return qs

    def processar(self, ofx_content: str | bytes, dry_run: bool = False) -> dict:
        """
        Parseia OFX via BRCobrança e reconcilia transações com parcelas não pagas.
        Levanta RuntimeError se a API BRCobrança estiver indisponível.

        Com dry_run=True a identificação é feita por inteiro, mas nenhuma baixa
        é gravada: as parcelas que seriam baixadas voltam em parcelas_quitadas
        e os resultados correspondentes ficam com simulada=True.

        Returns:
            {
                'dry_run': bool,
                'total_transacoes': int,
                'reconciliadas': int,
                'nao_reconciliadas': int,
                'sugeridas', 'ambiguas', 'pendentes', 'duplicadas', 'ja_pagas': int,
                'resultados': list[OFXReconciliacao],
                'parcelas_quitadas': list[Parcela],
                'parser': 'pycobranca',
            }
        """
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

        imobiliaria_id = _imobiliaria_id_do_escopo(self.imobiliaria, self.contrato)

        # Carregar parcelas não pagas em memória (para evitar N+1)
        parcelas_abertas = list(
            self._parcelas_escopo().filter(pago=False).select_related(
                'contrato', 'contrato__comprador', 'contrato__imobiliaria'
            ).order_by('data_vencimento', 'pk')
        ) if transacoes else []
        parcelas_usadas: set = set()  # pks já baixados (ou que seriam, na simulação)
        fitids_vistos: set = set()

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

            # Deduplicação (RN-01): FITID já importado nesta imobiliária (ou
            # repetido no próprio arquivo) não gera nova baixa.
            if tx.fitid and (tx.fitid in fitids_vistos
                             or fitid_ja_importado(tx.fitid, imobiliaria_id)):
                resultados.append(OFXReconciliacao(
                    tx, confianca='DUPLICADA',
                    motivo=f'Crédito já importado (FITID {tx.fitid}) — transação ignorada'
                ))
                continue
            if tx.fitid:
                fitids_vistos.add(tx.fitid)

            rec = self._reconciliar(tx, parcelas_abertas, parcelas_usadas)
            resultados.append(rec)

            if rec.reconciliada:
                if dry_run:
                    rec.simulada = True
                else:
                    erro = self._quitar(rec.parcela, tx)
                    if erro:
                        rec.parcelas_candidatas = [rec.parcela]
                        rec.parcela = None
                        rec.confianca = 'ERRO'
                        rec.motivo = f'Falha ao dar baixa na parcela: {erro}'
                        continue
                parcelas_usadas.add(rec.parcela.pk)
                parcelas_quitadas.append(rec.parcela)

        def contar(situacao):
            return sum(1 for r in resultados if r.confianca == situacao)

        rec_count = sum(1 for r in resultados if r.reconciliada)
        return {
            'dry_run': dry_run,
            'total_transacoes': len(transacoes),
            'reconciliadas': rec_count,
            'nao_reconciliadas': len(transacoes) - rec_count,
            'sugeridas': contar('SUGERIDA'),
            'ambiguas': contar('AMBIGUA'),
            'pendentes': sum(1 for r in resultados
                             if r.confianca == 'NAO_ENCONTRADA' and r.transacao.valor > 0),
            'duplicadas': contar('DUPLICADA'),
            'ja_pagas': contar('JA_PAGA'),
            'resultados': resultados,
            'parcelas_quitadas': parcelas_quitadas,
            'parser': 'pycobranca',
        }

    # -- identificação ------------------------------------------------------

    def _reconciliar(self, tx: OFXTransaction, parcelas: list,
                     usadas: set) -> OFXReconciliacao:
        """
        Aplica os critérios 1 a 5, na ordem. O primeiro que encontra parcela
        decide; nunca se escolhe uma entre várias (D05: sem "a mais antiga").
        """
        disponiveis = [p for p in parcelas if p.pk not in usadas]

        def ambigua(cands, descricao):
            return OFXReconciliacao(
                tx, confianca='AMBIGUA', criterio=4, candidatas=cands,
                motivo=(f'{len(cands)} parcelas candidatas ({descricao}) — '
                        'escolha a parcela'),
            )

        # Critério 1 — nosso número (identificador bancário único; sem janela)
        termos = _termos_memo(tx.memo)
        cands, origem = [], ''
        if tx.nosso_numero_extraido:
            cands = [p for p in disponiveis
                     if p.nosso_numero and p.nosso_numero == tx.nosso_numero_extraido]
            origem = 'extraído via BRCobrança'
        if not cands and termos:
            cands = [p for p in disponiveis if _nosso_numero_no_memo(p, termos)]
            origem = 'encontrado no MEMO'
        if len(cands) > 1:
            return ambigua(cands, f'mesmo nosso número {origem}')
        if cands:
            p = cands[0]
            nn = p.nosso_numero_formatado or p.nosso_numero
            if _valor_compativel(tx.valor, p, tx.data):
                return OFXReconciliacao(
                    tx, p, 'ALTA', criterio=1,
                    motivo=f'nosso número {nn} {origem} e valor compatível')
            return OFXReconciliacao(
                tx, confianca='SUGERIDA', criterio=1, candidatas=[p],
                motivo=(f'nosso número {nn} {origem}, mas o valor {_brl(tx.valor)} '
                        f'não é compatível com a parcela ({_brl(p.valor_atual)}) — '
                        'confirme a parcela'))

        # Nosso número de parcela já paga: o crédito pertence a ela. Não desce
        # para os critérios por valor, que baixariam outra parcela com o mesmo
        # dinheiro.
        paga = self._parcela_paga_por_nosso_numero(tx, termos, parcelas, usadas)
        if paga is not None:
            return OFXReconciliacao(
                tx, confianca='JA_PAGA', criterio=1,
                motivo=(f'O nosso número indica a parcela já paga '
                        f'({_descricao_parcela(paga)}) — confira antes de baixar outra'))

        if not tx.data:
            return OFXReconciliacao(
                tx, confianca='NAO_ENCONTRADA', criterio=5,
                motivo='Pendente de identificação: crédito sem data no extrato')

        # Critério 2 — contrato no MEMO, valor e vencimento compatíveis
        if tx.memo:
            memo = tx.memo.upper()
            cands = [
                p for p in disponiveis
                if p.contrato.numero_contrato and p.contrato.numero_contrato.upper() in memo
                and _na_janela(p, tx.data) and _valor_compativel(tx.valor, p, tx.data)
            ]
            if len(cands) > 1:
                return ambigua(cands, 'contrato do MEMO, valor e vencimento compatíveis')
            if cands:
                p = cands[0]
                if self._ha_parcela_paga_compativel(tx, p):
                    return OFXReconciliacao(
                        tx, confianca='SUGERIDA', criterio=2, candidatas=[p],
                        motivo=(f'{_descricao_parcela(p)} compatível, mas há parcela já paga '
                                'do mesmo contrato com valor e vencimento compatíveis — '
                                'confirme que este crédito não é o mesmo pagamento'))
                return OFXReconciliacao(
                    tx, p, 'MEDIA', criterio=2,
                    motivo=(f'contrato {p.contrato.numero_contrato} no MEMO, valor e '
                            f'vencimento ({p.data_vencimento:%d/%m/%Y}) compatíveis'))

        # Critério 3 — valor ±R$ 0,10 e vencimento em ±5 dias: só sugere
        cands = [p for p in disponiveis
                 if _na_janela(p, tx.data) and _valor_na_tolerancia(tx.valor, p)]
        if len(cands) > 1:
            return ambigua(cands, f'valor {_brl(tx.valor)} com vencimento em ±{JANELA_DIAS} dias')
        if cands:
            p = cands[0]
            return OFXReconciliacao(
                tx, confianca='SUGERIDA', criterio=3, candidatas=[p],
                motivo=(f'Sugestão: {_descricao_parcela(p)}, valor {_brl(p.valor_atual)}, '
                        f'vencimento {p.data_vencimento:%d/%m/%Y} — confirme a parcela'))

        # Critério 5 — nenhuma candidata
        return OFXReconciliacao(
            tx, confianca='NAO_ENCONTRADA', criterio=5,
            motivo='Pendente de identificação: nenhuma parcela correspondente')

    def _parcela_paga_por_nosso_numero(self, tx, termos, parcelas, usadas):
        """Parcela já paga (ou baixada neste arquivo) cujo nosso número está no crédito."""
        from django.db.models import Q

        def casa(p):
            if tx.nosso_numero_extraido and p.nosso_numero == tx.nosso_numero_extraido:
                return True
            return bool(termos) and _nosso_numero_no_memo(p, termos)

        for p in parcelas:
            if p.pk in usadas and casa(p):
                return p

        cond = Q()
        if tx.nosso_numero_extraido:
            cond |= Q(nosso_numero=tx.nosso_numero_extraido)
        if termos:
            brutos = _termos_brutos_memo(tx.memo) | termos
            cond |= Q(nosso_numero__in=brutos) | Q(nosso_numero_formatado__in=brutos)
        if not cond:
            return None
        for p in self._parcelas_escopo().filter(pago=True).filter(cond).select_related('contrato')[:5]:
            if casa(p):
                return p
        return None

    def _ha_parcela_paga_compativel(self, tx, parcela) -> bool:
        """
        Parcela já paga do mesmo contrato, com valor e vencimento compatíveis com
        o crédito, cuja baixa não veio de outro crédito OFX. É o caso da
        conciliação resolvida fora do OFX (baixa manual, sem FITID): reimportar
        o arquivo não pode baixar a parcela vizinha com o mesmo dinheiro.
        """
        pagas = (self._parcelas_escopo()
                 .filter(pago=True, contrato_id=parcela.contrato_id,
                         data_vencimento__gte=tx.data - timedelta(days=JANELA_DIAS),
                         data_vencimento__lte=tx.data + timedelta(days=JANELA_DIAS))
                 .exclude(historico_pagamentos__fitid_ofx__gt=''))
        for p in pagas:
            if _valor_na_tolerancia(tx.valor, p) or (
                    p.valor_pago is not None and abs(p.valor_pago - tx.valor) <= TOLERANCIA_VALOR):
                return True
        return False

    def _quitar(self, parcela, tx: OFXTransaction) -> str | None:
        """
        Baixa a parcela (ver _baixar_parcela_ofx).

        Returns: None em caso de sucesso, ou a mensagem de erro (a baixa é
        desfeita por inteiro e o erro vai para o resultado).
        """
        try:
            _baixar_parcela_ofx(parcela, tx)
        except Exception as e:
            logger.exception('OFX: erro ao quitar parcela pk=%s (FITID %s)', parcela.pk, tx.fitid)
            parcela.refresh_from_db()
            return str(e) or e.__class__.__name__
        return None


# ---------------------------------------------------------------------------
# Escolha manual (D05)
# ---------------------------------------------------------------------------

SALT_ESCOLHA = 'financeiro.ofx.escolha_manual'
VALIDADE_ESCOLHA_SEGUNDOS = 24 * 60 * 60


class ConciliacaoManualErro(Exception):
    """Escolha manual recusada; a mensagem é exibida ao usuário."""


def assinar_escolha(rec: OFXReconciliacao, usuario, imobiliaria) -> str:
    """
    Token assinado com os dados do crédito, para a escolha manual.

    A importação não é salva; o token leva o crédito de volta ao servidor sem
    que o navegador possa alterar valor, data ou FITID.
    """
    from django.core import signing
    tx = rec.transacao
    return signing.dumps({
        'u': usuario.pk,
        'i': imobiliaria.pk,
        'f': tx.fitid,
        'd': tx.data.isoformat() if tx.data else None,
        'v': str(tx.valor),
        'm': (tx.memo or '')[:200],
        's': rec.confianca,
        'c': rec.candidatos,
    }, salt=SALT_ESCOLHA)


def ler_escolha(token: str) -> dict:
    """Valida o token da escolha manual. Levanta ConciliacaoManualErro."""
    from django.core import signing
    try:
        return signing.loads(token or '', salt=SALT_ESCOLHA, max_age=VALIDADE_ESCOLHA_SEGUNDOS)
    except signing.SignatureExpired:
        raise ConciliacaoManualErro(
            'A escolha expirou. Importe o extrato novamente para conciliar este crédito.')
    except signing.BadSignature:
        raise ConciliacaoManualErro('Dados da transação inválidos. Importe o extrato novamente.')


def transacao_da_escolha(dados: dict) -> OFXTransaction:
    tx = OFXTransaction()
    tx.tipo = 'CREDIT'
    tx.fitid = dados.get('f') or ''
    tx.data = date.fromisoformat(dados['d']) if dados.get('d') else None
    tx.valor = Decimal(dados.get('v') or '0')
    tx.memo = dados.get('m') or ''
    return tx


def conciliar_manual(*, parcela_id: int, imobiliaria, dados: dict, usuario, ip=None):
    """
    Baixa a parcela escolhida pelo operador para o crédito do token, pelo mesmo
    caminho da baixa automática, gravando o FITID e o registro de auditoria na
    mesma transação de banco.

    A parcela precisa ser da imobiliária (o chamador já garantiu o escopo do
    usuário). Levanta ConciliacaoManualErro quando a baixa não pode ser feita.
    """
    from django.db import transaction
    from core.models import Imobiliaria, LogAuditoria
    from financeiro.models import Parcela, TipoParcela

    tx = transacao_da_escolha(dados)
    if not tx.fitid:
        raise ConciliacaoManualErro(
            'Crédito sem identificador (FITID) no extrato: registre o pagamento pela '
            'tela da parcela.')
    if tx.valor <= 0:
        raise ConciliacaoManualErro('Só créditos podem ser conciliados.')

    with transaction.atomic():
        # Serializa as escolhas da imobiliária: o mesmo FITID não pode baixar
        # duas parcelas em confirmações simultâneas.
        Imobiliaria.objects.select_for_update().filter(pk=imobiliaria.pk).first()
        parcela = (Parcela.objects.select_for_update()
                   .get(pk=parcela_id, contrato__imobiliaria=imobiliaria))
        if parcela.tipo_parcela != TipoParcela.NORMAL:
            raise ConciliacaoManualErro(
                'Só parcelas normais são conciliadas pelo extrato OFX.')
        if parcela.pago:
            raise ConciliacaoManualErro('A parcela escolhida já está paga.')
        if fitid_ja_importado(tx.fitid, imobiliaria.pk):
            raise ConciliacaoManualErro(
                f'Este crédito (FITID {tx.fitid}) já foi conciliado. Nada foi alterado.')

        candidatos = list(dados.get('c') or [])
        obs = (f'Quitado via OFX (escolha manual) — FITID: {tx.fitid} — '
               f'{tx.memo[:100] if tx.memo else ""}')
        _baixar_parcela_ofx(parcela, tx, observacoes=obs)

        situacao = dados.get('s') or ''
        data_txt = f' em {tx.data:%d/%m/%Y}' if tx.data else ''
        forma = ('escolhida entre as candidatas' if parcela.pk in candidatos
                 else 'escolhida pela pesquisa')
        LogAuditoria.objects.create(
            usuario=usuario if getattr(usuario, 'is_authenticated', False) else None,
            acao='PAGAMENTO',
            entidade='Parcela',
            entidade_pk=parcela.pk,
            ip_address=ip or None,
            descricao=(
                f'Conciliação OFX por escolha manual: crédito de {_brl(tx.valor)}{data_txt} '
                f'(FITID {tx.fitid}) baixado na {_descricao_parcela(parcela)}, {forma}. '
                f'Situação na importação: {situacao or "—"}. '
                f'Candidatas apresentadas (ids): {candidatos or "nenhuma"}.'
            ),
        )
    return parcela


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
        dry_run: se True, faz a identificação completa sem gravar baixas

    Returns: resultado do processamento (ver OFXService.processar)
    """
    service = OFXService(imobiliaria=imobiliaria, contrato=contrato)
    return service.processar(arquivo_content, dry_run=dry_run)
