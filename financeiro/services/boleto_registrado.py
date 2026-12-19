"""
Boleto registrado no banco pelo Cobrança_API (C6, Sicoob, Inter) — D40.

Decisão D40 (19/12/2026): a 2ª via do boleto registrado no banco é o próprio
título registrado. Para essas contas não há 2ª via local: portal, tela da
imobiliária e robô do WhatsApp entregam o PDF e a linha digitável do título
registrado (o banco cobra a multa e os juros registrados no pagamento) e
mostram o valor atualizado (D32) só como informação. As contas offline
(pyCobrança) continuam com a 2ª via local (`BoletoService.gerar_segunda_via`).

Uma regra só para saber se o boleto é registrado (a mesma da tela de 2ª via,
HU-08): o provedor da parcela ou, sem ele, o da conta; registrado é qualquer
provedor que não seja o offline (`pycobranca` ou o legado `brcobranca`).
"""
import logging

logger = logging.getLogger(__name__)

# Tempos do Cobrança_API registrado para quem responde dentro de uma
# requisição web (portal do comprador, robô do WhatsApp): o gunicorn do
# Render corta em 120 s e o serviço, no plano gratuito, leva ~1 min para
# acordar. 45 s por chamada, 2 tentativas, 2 s entre elas e teto de 100 s
# somando todas as chamadas feitas pelo mesmo cliente (credencial, emissão,
# consulta do PDF): pior caso 100 s < 120 s.
API_INTERATIVA_TIMEOUT = 45
API_INTERATIVA_TENTATIVAS = 2
API_INTERATIVA_DELAY = 2
API_INTERATIVA_LIMITE_TOTAL = 100


def cliente_api_interativo():
    """BoletoApiClient com os tempos de quem responde dentro da requisição."""
    from financeiro.services.boleto_api_client import BoletoApiClient
    return BoletoApiClient(
        timeout=API_INTERATIVA_TIMEOUT,
        max_tentativas=API_INTERATIVA_TENTATIVAS,
        delay_inicial=API_INTERATIVA_DELAY,
        limite_total=API_INTERATIVA_LIMITE_TOTAL,
    )


def provider_da_parcela(parcela, conta=None):
    """
    Provedor que emitiu (ou emitiria) o boleto da parcela: o gravado na
    parcela; sem ele, o da conta informada ou, na falta dela, o da conta da
    parcela. Pode ser ''.
    """
    if parcela.provider:
        return parcela.provider
    if conta is None:
        conta = parcela.conta_bancaria if parcela.conta_bancaria_id else None
    return getattr(conta, 'provider', '') or ''


def provider_registrado(provider):
    """True para os provedores de cobrança registrada (não offline)."""
    from core.models import PROVIDER_OFFLINE_LEGADO, ProviderBoleto
    return bool(provider) and provider not in (ProviderBoleto.PYCOBRANCA, PROVIDER_OFFLINE_LEGADO)


def boleto_registrado_por_api(parcela, conta=None):
    """
    D40: True quando o boleto da parcela é (ou será) registrado no banco
    pelo Cobrança_API — sem 2ª via local.
    """
    return provider_registrado(provider_da_parcela(parcela, conta))


def _pdf_guardado(parcela):
    if parcela.boleto_pdf_db:
        return bytes(parcela.boleto_pdf_db)
    if parcela.boleto_pdf:
        try:
            with parcela.boleto_pdf.open('rb') as f:
                conteudo = f.read()
            if conteudo:
                return conteudo
        except Exception:  # noqa: BLE001 — arquivo ausente no storage: tenta o gateway
            logger.warning('PDF do boleto da parcela pk=%s ausente no storage', parcela.pk)
    return None


def pdf_boleto_registrado(parcela, conta=None, cliente=None, gravar=True):
    """
    PDF do título já registrado, sem registrar de novo: o guardado na parcela
    ou, na falta dele, o devolvido pela consulta da cobrança no Cobrança_API
    (GET /cobranca/{id}). `cliente` é um BoletoApiClient já configurado (o
    portal passa um com tempos menores). Com `gravar`, o PDF consultado fica
    em `boleto_pdf_db` (só quando vazio) para os próximos downloads não
    dependerem do serviço acordado. None quando não há PDF.
    """
    conteudo = _pdf_guardado(parcela)
    if conteudo:
        return conteudo
    if not parcela.cobranca_id:
        return None
    if conta is None:
        conta = parcela.conta_bancaria if parcela.conta_bancaria_id else None
    if cliente is None:
        from financeiro.services.boleto_api_client import BoletoApiClient
        cliente = BoletoApiClient()
    try:
        r = cliente.consultar_cobranca(
            parcela.cobranca_id, getattr(conta, 'tenant_id', '') or '',
            parcela.provider or getattr(conta, 'provider', '') or '',
            bapi_token=(getattr(conta, 'bapi_token', '') or None),
        )
    except Exception as e:  # noqa: BLE001
        logger.exception('Consulta da cobrança da parcela pk=%s falhou: %s', parcela.pk, e)
        return None
    pdf = r.get('pdf_content') if r.get('sucesso') else None
    if not pdf:
        logger.warning('Cobrança da parcela pk=%s sem PDF na consulta: %s',
                       parcela.pk, r.get('erro') or 'sem pdf_base64')
        return None
    if gravar:
        try:
            parcela.boleto_pdf_db = pdf
            parcela.save(update_fields=['boleto_pdf_db'])
        except Exception as e:  # noqa: BLE001 — o download segue mesmo sem gravar
            logger.warning('PDF registrado da parcela pk=%s não gravado: %s', parcela.pk, e)
    return pdf
