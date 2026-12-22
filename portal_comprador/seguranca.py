"""
Segurança da conta do Portal do Comprador.

- Links de e-mail montados a partir de ``SITE_URL`` (nunca do Host do pedido).
- Limites de tentativas por IP real e por documento (cache).
- Bloqueio do login por documento após falhas seguidas.
- Tokens assinados de confirmação de conta, de troca de e-mail e de
  redefinição de senha (este sem o hash da senha no link).
- E-mails da conta: todos saem por ``send_mail`` (o backend do modo de teste
  continua valendo).
"""
import hashlib
import logging
import re
import secrets

from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import signing
from django.core.cache import cache
from django.core.mail import send_mail
from django.urls import reverse
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.encoding import force_bytes
from django.utils.http import base36_to_int, urlsafe_base64_encode

from core.utils import limites

logger = logging.getLogger(__name__)

VALIDADE_CONFIRMACAO = 24 * 3600   # confirmação da conta e da troca de e-mail
VALIDADE_REDEFINICAO = 3600        # link de "esqueci a senha"

SALT_VERIFICACAO = 'portal-comprador.verificacao-conta.v2'
SALT_TROCA_EMAIL = 'portal-comprador.troca-email.v1'

# Login: falhas por documento antes do bloqueio, janela e duração do bloqueio.
LOGIN_FALHAS_MAX = 10
LOGIN_JANELA = 15 * 60
LOGIN_BLOQUEIO = 15 * 60


# =============================================================================
# Utilidades
# =============================================================================

def so_digitos(valor):
    return re.sub(r'\D', '', valor or '')


def chave_documento(documento):
    """Chave de cache do documento sem guardar o CPF/CNPJ em claro."""
    return hashlib.sha256(f'{settings.SECRET_KEY}:{documento}'.encode()).hexdigest()[:32]


def impressao_email(email):
    """Impressão do e-mail (HMAC): prende um token ao e-mail sem expô-lo."""
    return salted_hmac('portal-comprador.email', (email or '').strip().lower()).hexdigest()[:24]


def link_absoluto(request, caminho):
    """
    Link absoluto para e-mail a partir de ``SITE_URL``. Só em DEBUG, com
    ``SITE_URL`` vazio, usa o endereço do pedido.
    """
    from core.parametros import get_param
    base = (get_param('SITE_URL', getattr(settings, 'SITE_URL', '')) or '').strip().rstrip('/')
    if base:
        return f'{base}{caminho}'
    if settings.DEBUG and request is not None:
        return request.build_absolute_uri(caminho)
    logger.error('SITE_URL não configurado: link de e-mail do portal sem domínio.')
    return caminho


def _falha_cache(operacao, exc):
    """
    O cache (Redis no Render) não respondeu: os limites deixam passar (falha
    aberta) e o portal segue funcionando; a falha fica no log.
    """
    logger.warning('Portal: cache indisponível em %s (%s); limite liberado.', operacao, exc)


def limite_excedido(chave, limite, janela):
    """
    Conta uma tentativa em ``chave`` (janela fixa de ``janela`` segundos a
    partir da primeira) e diz se o limite foi ultrapassado. Sem cache
    (Redis fora do ar), não bloqueia: devolve False e registra no log.
    """
    return limites.contar(f'portal_rl:{chave}', janela) > limite


def tentativas(chave):
    """Tentativas já contadas em ``chave`` (0 sem cache ou sem tentativas)."""
    return limites.total(f'portal_rl:{chave}')


# =============================================================================
# Login: bloqueio por documento
# =============================================================================

def _k_falhas(documento):
    return f'portal_login_falhas:{chave_documento(documento)}'


def _k_bloqueio(documento):
    return f'portal_login_bloqueio:{chave_documento(documento)}'


def documento_bloqueado(documento):
    try:
        return bool(cache.get(_k_bloqueio(documento)))
    except Exception as e:  # noqa: BLE001
        _falha_cache('documento_bloqueado', e)
        return False


def registrar_falha_login(documento):
    """Conta uma falha; na 10ª em 15 min o documento fica bloqueado por 15 min."""
    if limite_excedido(_k_falhas(documento), LOGIN_FALHAS_MAX - 1, LOGIN_JANELA):
        try:
            cache.set(_k_bloqueio(documento), 1, timeout=LOGIN_BLOQUEIO)
            cache.delete(f'portal_rl:{_k_falhas(documento)}')
        except Exception as e:  # noqa: BLE001
            _falha_cache('registrar_falha_login', e)


def limpar_falhas_login(documento):
    try:
        cache.delete_many([f'portal_rl:{_k_falhas(documento)}', _k_bloqueio(documento)])
    except Exception as e:  # noqa: BLE001
        _falha_cache('limpar_falhas_login', e)


# =============================================================================
# Senha atual (Alterar senha e troca de e-mail em Meus dados)
# =============================================================================
#
# Quem está com a sessão de outra pessoa (aparelho compartilhado) não testa
# senhas sem limite: 5 erros em 15 min param a conferência da senha atual da
# conta até a janela acabar.

SENHA_ATUAL_FALHAS_MAX = 5
SENHA_ATUAL_JANELA = 15 * 60
MENSAGEM_SENHA_ATUAL_BLOQUEADA = (
    'Muitas tentativas com a senha atual. Aguarde 15 minutos e tente novamente.'
)


def _k_senha_atual(usuario):
    return f'senha_atual:{usuario.pk}'


def senha_atual_bloqueada(usuario):
    return tentativas(_k_senha_atual(usuario)) >= SENHA_ATUAL_FALHAS_MAX


def conferir_senha_atual(usuario, senha):
    """
    True quando ``senha`` é a senha da conta. Cada erro conta para o limite;
    com o limite atingido não confere (devolve False) até a janela acabar.
    """
    if senha_atual_bloqueada(usuario):
        return False
    if usuario.check_password(senha):
        return True
    limite_excedido(_k_senha_atual(usuario), SENHA_ATUAL_FALHAS_MAX, SENHA_ATUAL_JANELA)
    return False


def documento_da_conta(acesso):
    username = acesso.usuario.username or ''
    return username[len('comprador_'):] if username.startswith('comprador_') else username


# =============================================================================
# Confirmação da conta (auto-cadastro)
# =============================================================================

def gerar_token_verificacao(acesso):
    """
    Token da confirmação da conta: preso ao acesso, a um código aleatório
    guardado em ``token_verificacao`` (apagado no uso e trocado a cada
    reenvio → uso único) e ao e-mail do cadastro. Vale 24 h.
    """
    nonce = secrets.token_urlsafe(24)
    acesso.token_verificacao = nonce
    acesso.save(update_fields=['token_verificacao'])
    return signing.dumps(
        {'a': acesso.pk, 'n': nonce, 'e': impressao_email(acesso.comprador.email)},
        salt=SALT_VERIFICACAO,
    )


def acesso_do_token_verificacao(token):
    """Acesso pendente do token, ou None se inválido, expirado ou já usado."""
    from .models import AcessoComprador
    try:
        dados = signing.loads(token, salt=SALT_VERIFICACAO, max_age=VALIDADE_CONFIRMACAO)
        acesso = (AcessoComprador.objects.select_related('usuario', 'comprador')
                  .get(pk=dados['a']))
    except (signing.BadSignature, AcessoComprador.DoesNotExist, KeyError, TypeError, ValueError):
        return None
    if (acesso.email_verificado or not acesso.token_verificacao
            or not constant_time_compare(acesso.token_verificacao, str(dados.get('n', '')))
            or not constant_time_compare(impressao_email(acesso.comprador.email),
                                         str(dados.get('e', '')))):
        return None
    return acesso


def marcar_verificado(acesso):
    acesso.email_verificado = True
    acesso.token_verificacao = None
    acesso.save(update_fields=['email_verificado', 'token_verificacao'])


# =============================================================================
# Troca de e-mail (Meus dados)
# =============================================================================

def gerar_token_troca_email(acesso, novo_email):
    """Token preso ao acesso, ao novo e-mail e ao e-mail atual (24 h)."""
    return signing.dumps(
        {'a': acesso.pk, 'e': novo_email,
         'f': impressao_email(acesso.comprador.email)},
        salt=SALT_TROCA_EMAIL,
    )


def troca_do_token(token):
    """(acesso, novo_email) do token, ou (None, None) se inválido/expirado/usado."""
    from .models import AcessoComprador
    try:
        dados = signing.loads(token, salt=SALT_TROCA_EMAIL, max_age=VALIDADE_CONFIRMACAO)
        acesso = (AcessoComprador.objects.select_related('usuario', 'comprador')
                  .get(pk=dados['a']))
        novo = str(dados['e']).strip()
    except (signing.BadSignature, AcessoComprador.DoesNotExist, KeyError, TypeError, ValueError):
        return None, None
    # O e-mail atual mudou depois do pedido (outra troca, a imobiliária…) → link morto.
    if not novo or not acesso.ativo or not constant_time_compare(
            impressao_email(acesso.comprador.email), str(dados.get('f', ''))):
        return None, None
    return acesso, novo


# =============================================================================
# Redefinição de senha
# =============================================================================

class TokenRedefinicaoPortal(PasswordResetTokenGenerator):
    """
    Token do "esqueci a senha" do portal (gerador do Django): não contém a
    senha, vale uma vez (muda com a senha e o último login) e expira em 1 h,
    independente do PASSWORD_RESET_TIMEOUT global.
    """
    key_salt = 'portal_comprador.seguranca.TokenRedefinicaoPortal'

    def check_token(self, user, token):
        if not super().check_token(user, token):
            return False
        try:
            ts = base36_to_int(token.split('-')[0])
        except ValueError:
            return False
        return (self._num_seconds(self._now()) - ts) <= VALIDADE_REDEFINICAO


token_redefinicao = TokenRedefinicaoPortal()


def caminho_redefinicao(usuario):
    return reverse('portal_comprador:redefinir_senha', kwargs={
        'uidb64': urlsafe_base64_encode(force_bytes(usuario.pk)),
        'token': token_redefinicao.make_token(usuario),
    })


# =============================================================================
# E-mails
# =============================================================================

def _enviar(assunto, corpo, destino):
    if not destino:
        return
    # A tela não muda com a falha (não revela se o e-mail existe), mas a falha
    # fica no log: antes, com fail_silently=True, ela sumia sem registro.
    try:
        send_mail(
            subject=assunto,
            message=corpo,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[destino],
        )
    except Exception:
        from notificacoes.modo_teste import mascarar_email
        logger.exception('[Portal] falha ao enviar e-mail "%s" para %s',
                         assunto, mascarar_email(destino))


def enviar_confirmacao_conta(request, acesso):
    comprador = acesso.comprador
    token = gerar_token_verificacao(acesso)
    link = link_absoluto(request, reverse('portal_comprador:verificar_email',
                                          kwargs={'token': token}))
    _enviar(
        'Confirme sua conta — Portal do Comprador',
        f'Olá, {comprador.nome}!\n\n'
        f'Recebemos um pedido de criação de conta no Portal do Comprador com o seu '
        f'CPF/CNPJ. Para ativá-la, abra o link abaixo (válido por 24 horas, uma só vez) '
        f'e informe a senha escolhida no cadastro:\n\n{link}\n\n'
        f'Se não foi você, ignore este e-mail: a conta não será ativada. Se quiser '
        f'acessar o portal, use "Esqueci minha senha" na tela de entrada.',
        comprador.email,
    )


def enviar_aviso_conta_existente(request, acesso):
    comprador = acesso.comprador
    link = link_absoluto(request, reverse('portal_comprador:esqueci_senha'))
    _enviar(
        'Tentativa de criar conta — Portal do Comprador',
        f'Olá, {comprador.nome}!\n\n'
        f'Alguém tentou criar uma conta no Portal do Comprador com o seu CPF/CNPJ, '
        f'mas você já tem uma conta. Nenhuma conta nova foi criada.\n\n'
        f'Se foi você e não lembra a senha, use "Esqueci minha senha":\n\n{link}\n\n'
        f'Se não foi você, nenhuma ação é necessária.',
        comprador.email,
    )


def enviar_confirmacao_troca_email(request, acesso, novo_email):
    token = gerar_token_troca_email(acesso, novo_email)
    link = link_absoluto(request, reverse('portal_comprador:confirmar_troca_email',
                                          kwargs={'token': token}))
    _enviar(
        'Confirme seu novo e-mail — Portal do Comprador',
        f'Olá, {acesso.comprador.nome}!\n\n'
        f'Foi pedida a troca do e-mail da sua conta no Portal do Comprador para este '
        f'endereço. Para confirmar, abra o link abaixo (válido por 24 horas):\n\n{link}\n\n'
        f'Até a confirmação, o e-mail anterior continua valendo. Se não foi você, '
        f'ignore esta mensagem.',
        novo_email,
    )


def enviar_aviso_troca_email(request, acesso, novo_email):
    """Aviso ao e-mail ATUAL de que foi pedida a troca."""
    from notificacoes.modo_teste import mascarar_email
    link = link_absoluto(request, reverse('portal_comprador:login'))
    _enviar(
        'Pedido de troca de e-mail — Portal do Comprador',
        f'Olá, {acesso.comprador.nome}!\n\n'
        f'Foi pedida a troca do e-mail da sua conta no Portal do Comprador para '
        f'{mascarar_email(novo_email)}. A troca só vale depois da confirmação '
        f'enviada ao novo endereço.\n\n'
        f'Se não foi você, entre no portal e troque a sua senha ({link}) e avise a '
        f'imobiliária.',
        acesso.comprador.email,
    )


def enviar_redefinicao_senha(request, acesso):
    link = link_absoluto(request, caminho_redefinicao(acesso.usuario))
    _enviar(
        'Redefinição de senha — Portal do Comprador',
        f'Olá, {acesso.comprador.nome}!\n\n'
        f'Clique no link abaixo para redefinir sua senha (válido por 1 hora, uma só vez):\n\n'
        f'{link}\n\n'
        f'Se não solicitou, ignore este e-mail.',
        acesso.comprador.email,
    )
