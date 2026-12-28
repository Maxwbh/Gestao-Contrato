"""
Onboarding do Boleto-API (modelo stateless): provisiona as credenciais do banco
(cifradas na ContaBancaria) no gateway via POST /credenciais e guarda o token
bapi_ devolvido (cifrado). Inclui recadastro automático no 401/424.
"""
import logging

from .boleto_api_client import BoletoApiClient

logger = logging.getLogger(__name__)


def onboard_conta(conta, client=None) -> dict:
    """
    Envia as credenciais decifradas da conta para POST /credenciais e grava o
    bapi_token devolvido (cifrado). Retorna {'sucesso': bool, 'erro'?}.
    """
    if not conta.tenant_id:
        return {'sucesso': False, 'erro': 'Conta sem tenant_id.'}
    credenciais = conta.credenciais
    if not credenciais:
        return {'sucesso': False, 'erro': 'Conta sem credenciais do banco cadastradas.'}
    client = client or BoletoApiClient()
    ambiente = getattr(conta, 'boleto_api_ambiente', '') or 'homologacao'
    resultado = client.criar_credenciais(conta.tenant_id, conta.provider, credenciais,
                                         ambiente=ambiente)
    if not resultado.get('sucesso'):
        return resultado
    conta.set_bapi_token(resultado['bapi_token'])
    conta.save(update_fields=['bapi_token_cifrado', 'bapi_token_criado_em'])
    logger.info('[BoletoAPI] onboarding OK conta=%s tenant=%s ambiente=%s',
                conta.pk, conta.tenant_id, resultado.get('ambiente', ambiente))
    return {'sucesso': True, 'ambiente': resultado.get('ambiente', ambiente)}


def inscrever_eventos_conta(conta, url, client=None) -> dict:
    """
    Inscreve `url` para receber os eventos do tenant da conta, guarda o
    segredo HMAC (cifrado) e manda o `ping` de teste.

    O segredo só vem inteiro na criação da inscrição; se ela já existia, ele é
    rotacionado — o anterior deixa de valer na hora, e o novo já fica gravado.
    Retorna {'sucesso': bool, 'teste': {...}, 'erro'?}. O segredo nunca sai daqui.
    """
    client = client or BoletoApiClient()
    tok = garantir_bapi_token(conta, client=client)
    if not tok.get('sucesso'):
        return tok
    token = tok['bapi_token']
    insc = client.inscrever_eventos(conta.tenant_id, url, token)
    if not insc.get('sucesso'):
        return insc
    secret = insc.get('secret') or ''
    if not secret:
        rot = client.rotacionar_segredo_eventos(conta.tenant_id, token)
        if not rot.get('sucesso'):
            return rot
        secret = rot.get('secret') or ''
    if not secret:
        return {'sucesso': False, 'erro': 'O serviço não devolveu o segredo dos eventos.'}
    conta.set_evento_secret(secret)
    conta.save(update_fields=['evento_secret_cifrado', 'eventos_inscritos_em'])
    teste = client.testar_eventos(conta.tenant_id, token)
    logger.info('[BoletoAPI] eventos inscritos conta=%s tenant=%s teste=%s',
                conta.pk, conta.tenant_id, teste.get('sucesso'))
    return {'sucesso': True, 'teste': teste}


def garantir_bapi_token(conta, client=None) -> dict:
    """
    Garante que a conta tem um bapi_token; se não tiver, faz onboarding.
    Retorna {'sucesso': bool, 'bapi_token'?, 'erro'?}.
    """
    if conta.bapi_token:
        return {'sucesso': True, 'bapi_token': conta.bapi_token}
    resultado = onboard_conta(conta, client=client)
    if not resultado.get('sucesso'):
        return resultado
    return {'sucesso': True, 'bapi_token': conta.bapi_token}


def com_retry_credencial(conta, fn, client=None) -> dict:
    """
    Executa fn(bapi_token) e, se o resultado falhar por credencial (401/424),
    refaz o onboarding e tenta uma vez mais. `fn` recebe o token e devolve o
    dict de resultado do cliente.
    """
    tok = garantir_bapi_token(conta, client=client)
    if not tok.get('sucesso'):
        return tok
    resultado = fn(tok['bapi_token'])
    if isinstance(resultado, dict) and resultado.get('motivo') == 'credencial':
        logger.warning('[BoletoAPI] 401/424 — recadastrando credenciais conta=%s', conta.pk)
        ob = onboard_conta(conta, client=client)
        if not ob.get('sucesso'):
            return ob
        resultado = fn(conta.bapi_token)
    return resultado
