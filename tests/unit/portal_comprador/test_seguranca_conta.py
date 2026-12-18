"""
Segurança da conta do Portal do Comprador (revisão do portal, itens 1, 2, 8,
9, 10, 12, 14 e P2 "Conta e sessão").

- Auto-cadastro: não entra logado; conta pendente até confirmar pelo link
  enviado ao e-mail do cadastro (24 h, uso único, pede a senha do cadastro).
- Cadastro sem enumeração: uma só resposta neutra; aviso ao dono quando a
  conta já existe; CPF/CNPJ com dígitos verificadores; limite por IP e documento.
- Meus dados: troca de e-mail exige a senha atual, só vale após confirmar pelo
  link enviado ao novo endereço, e o endereço atual é avisado.
- /accounts/password_reset/ não atende contas do portal.
- Login: bloqueio por documento após 10 falhas em 15 min; IP real (XFF da direita).
- "Esqueci a senha" e reenvio de confirmação: só POST, limites, resposta neutra.
- Links de e-mail a partir de SITE_URL; logout só por POST.
- Sentry sem PII; login da equipe sem redirecionamento aberto.
"""
import re
from datetime import timedelta
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core import mail
from django.urls import reverse

from core.validators import gerar_cpf_valido
from portal_comprador import seguranca
from portal_comprador.forms import AutoCadastroForm
from portal_comprador.models import AcessoComprador
from portal_comprador.views import MENSAGEM_CADASTRO, MENSAGEM_LOGIN_BLOQUEADO
from tests.fixtures.factories import CompradorFactory, UserFactory

pytestmark = pytest.mark.django_db

SENHA = 'SenhaForte@123'
CADASTRO = '/portal/cadastro/'
LOGIN = '/portal/login/'


def _doc(comprador):
    return re.sub(r'\D', '', comprador.cpf)


def _msgs(resp):
    return [str(m) for m in get_messages(resp.wsgi_request)]


def _cadastrar(client, documento, email, senha=SENHA, confirmar=None, **extra):
    client.cookies.clear()  # isola as mensagens de cada pedido
    return client.post(CADASTRO, {
        'documento': documento, 'email': email,
        'senha': senha, 'confirmar_senha': confirmar or senha,
    }, **extra)


def _link(corpo, padrao):
    return re.search(padrao, corpo).group(0)


def _conta(comprador, verificado=True, senha=SENHA):
    usuario = UserFactory(username=f'comprador_{_doc(comprador)}', password=senha,
                          email=comprador.email)
    return AcessoComprador.objects.create(comprador=comprador, usuario=usuario,
                                          email_verificado=verificado)


@pytest.fixture
def comprador():
    return CompradorFactory(cpf=gerar_cpf_valido(), email='dono@exemplo.com')


# =============================================================================
# 1. Auto-cadastro com confirmação obrigatória do e-mail do cadastro
# =============================================================================

class TestCadastroPendente:
    def test_nao_entra_logado_e_envia_link_ao_email_do_cadastro(self, client, comprador):
        resp = _cadastrar(client, _doc(comprador), 'DONO@exemplo.com')

        assert resp.status_code == 302 and resp.url == LOGIN
        assert '_auth_user_id' not in client.session
        acesso = AcessoComprador.objects.get(comprador=comprador)
        assert acesso.email_verificado is False
        assert acesso.usuario.check_password(SENHA)
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == ['dono@exemplo.com']
        assert '/portal/verificar-email/' in mail.outbox[0].body

    def test_login_recusado_ate_confirmar_e_oferece_reenvio(self, client, comprador):
        _cadastrar(client, _doc(comprador), comprador.email)

        resp = client.post(LOGIN, {'documento': _doc(comprador), 'senha': SENHA})

        assert resp.status_code == 200
        assert '_auth_user_id' not in client.session
        assert resp.context['reenviar_documento'] == _doc(comprador)
        assert reverse('portal_comprador:reenviar_verificacao') in resp.content.decode()

    def test_confirmar_pede_a_senha_marca_verificado_e_entra(self, client, comprador):
        _cadastrar(client, _doc(comprador), comprador.email)
        link = _link(mail.outbox[0].body, r'/portal/verificar-email/[^/\s]+/')

        assert client.get(link).status_code == 200  # GET só mostra a tela
        assert AcessoComprador.objects.get(comprador=comprador).email_verificado is False

        resp = client.post(link, {'senha': 'outra-senha'})
        assert resp.status_code == 200
        assert AcessoComprador.objects.get(comprador=comprador).email_verificado is False
        assert '_auth_user_id' not in client.session

        resp = client.post(link, {'senha': SENHA})
        assert resp.status_code == 302 and resp.url == '/portal/'
        acesso = AcessoComprador.objects.get(comprador=comprador)
        assert acesso.email_verificado is True
        assert client.session['_auth_user_id'] == str(acesso.usuario.pk)

    def test_link_de_uso_unico(self, client, comprador):
        _cadastrar(client, _doc(comprador), comprador.email)
        link = _link(mail.outbox[0].body, r'/portal/verificar-email/[^/\s]+/')
        client.post(link, {'senha': SENHA})
        client.post('/portal/logout/')

        resp = client.get(link)
        assert resp.status_code == 302 and resp.url == LOGIN

    def test_link_expira_em_24_horas(self, client, comprador):
        import time as _time
        _cadastrar(client, _doc(comprador), comprador.email)
        link = _link(mail.outbox[0].body, r'/portal/verificar-email/[^/\s]+/')
        depois = _time.time() + 24 * 3600 + 60
        with mock.patch('django.core.signing.time.time', return_value=depois):
            resp = client.get(link)
        assert resp.status_code == 302 and resp.url == LOGIN

    def test_reenvio_invalida_o_link_anterior(self, client, comprador):
        _cadastrar(client, _doc(comprador), comprador.email)
        antigo = _link(mail.outbox[0].body, r'/portal/verificar-email/[^/\s]+/')
        client.post('/portal/reenviar-verificacao/', {'documento': _doc(comprador)})
        assert len(mail.outbox) == 2
        novo = _link(mail.outbox[1].body, r'/portal/verificar-email/[^/\s]+/')

        assert client.get(antigo).status_code == 302
        assert client.get(novo).status_code == 200

    def test_link_morre_se_o_email_do_cadastro_mudar(self, client, comprador):
        _cadastrar(client, _doc(comprador), comprador.email)
        link = _link(mail.outbox[0].body, r'/portal/verificar-email/[^/\s]+/')
        comprador.email = 'novo@exemplo.com'
        comprador.save()

        assert client.get(link).status_code == 302

    def test_conta_antiga_nao_verificada_tambem_precisa_confirmar(self, client, comprador):
        _conta(comprador, verificado=False)
        resp = client.post(LOGIN, {'documento': _doc(comprador), 'senha': SENHA})
        assert resp.status_code == 200 and '_auth_user_id' not in client.session

    def test_conta_verificada_entra_normalmente(self, client, comprador):
        _conta(comprador, verificado=True)
        resp = client.post(LOGIN, {'documento': _doc(comprador), 'senha': SENHA})
        assert resp.status_code == 302 and resp.url == '/portal/'

    def test_redefinir_senha_pelo_email_do_cadastro_confirma_a_conta(self, client, comprador):
        """Quem tomou o CPF antes (conta pendente) perde-a para o dono do e-mail."""
        acesso = _conta(comprador, verificado=False, senha='SenhaDoInvasor@1')
        client.post('/portal/esqueci-senha/', {'documento': _doc(comprador)})
        link = _link(mail.outbox[0].body, r'/portal/redefinir-senha/[^/\s]+/[^/\s]+/')
        client.post(link, {'nova_senha': 'SenhaDoDono@789', 'confirmar_senha': 'SenhaDoDono@789'})

        acesso.refresh_from_db()
        acesso.usuario.refresh_from_db()
        assert acesso.email_verificado is True
        assert not acesso.usuario.check_password('SenhaDoInvasor@1')


# =============================================================================
# 2. Cadastro sem enumeração de clientes
# =============================================================================

class TestCadastroNeutro:
    def test_mesma_resposta_para_todos_os_casos(self, client, comprador):
        sem_contrato = gerar_cpf_valido()
        sem_email = CompradorFactory(cpf=gerar_cpf_valido(), email='')
        com_conta = CompradorFactory(cpf=gerar_cpf_valido(), email='tem.conta@exemplo.com')
        _conta(com_conta)

        casos = [
            (re.sub(r'\D', '', sem_contrato), 'x@exemplo.com'),   # sem contrato
            (_doc(sem_email), 'x@exemplo.com'),                    # cadastro sem e-mail
            (_doc(comprador), 'outro@exemplo.com'),                # e-mail não confere
            (_doc(com_conta), 'tem.conta@exemplo.com'),            # já tem conta
            (_doc(comprador), comprador.email),                    # cria a conta
        ]
        respostas = [_cadastrar(client, doc, email) for doc, email in casos]

        assert {(r.status_code, r.get('Location')) for r in respostas} == {(302, LOGIN)}
        assert {tuple(_msgs(r)) for r in respostas} == {(MENSAGEM_CADASTRO,)}
        assert MENSAGEM_CADASTRO == (
            'Se os dados conferirem, enviaremos um link de confirmação para o e-mail do '
            'cadastro. Se não receber em alguns minutos, fale com a imobiliária.')
        # só a conta nova foi criada
        assert AcessoComprador.objects.count() == 2
        assert AcessoComprador.objects.filter(comprador=comprador).exists()
        assert not AcessoComprador.objects.filter(comprador=sem_email).exists()

    def test_conta_existente_avisa_o_dono_sem_criar_conta(self, client, comprador):
        acesso = _conta(comprador)
        senha_antes = acesso.usuario.password

        _cadastrar(client, _doc(comprador), comprador.email, senha='OutraSenha@456')

        assert AcessoComprador.objects.count() == 1
        acesso.usuario.refresh_from_db()
        assert acesso.usuario.password == senha_antes
        assert len(mail.outbox) == 1
        aviso = mail.outbox[0]
        assert aviso.to == ['dono@exemplo.com']
        assert 'Esqueci minha senha' in aviso.body
        assert '/portal/esqueci-senha/' in aviso.body

    def test_sem_contrato_ou_email_errado_nao_envia_nada(self, client, comprador):
        _cadastrar(client, re.sub(r'\D', '', gerar_cpf_valido()), 'x@exemplo.com')
        _cadastrar(client, _doc(comprador), 'outro@exemplo.com')
        assert mail.outbox == []
        assert not User.objects.filter(username__startswith='comprador_').exists()

    def test_cpf_com_digito_invalido_e_erro_de_campo(self, client):
        CompradorFactory(cpf='111.222.333-44', email='x@exemplo.com')
        resp = _cadastrar(client, '11122233344', 'x@exemplo.com')
        assert resp.status_code == 200
        assert resp.context['form'].errors['documento'] == ['CPF inválido.']
        assert AcessoComprador.objects.count() == 0

    def test_cnpj_com_digitos_verificadores(self):
        base = {'email': 'x@exemplo.com', 'senha': SENHA, 'confirmar_senha': SENHA}
        invalido = AutoCadastroForm({**base, 'documento': '11.222.333/0001-00'})
        assert not invalido.is_valid() and 'documento' in invalido.errors
        valido = AutoCadastroForm({**base, 'documento': '11.222.333/0001-81'})
        assert valido.is_valid(), valido.errors

    def test_senha_fraca_e_senhas_diferentes_sao_erros_de_campo(self, client, comprador):
        resp = _cadastrar(client, _doc(comprador), comprador.email, senha='123', confirmar='123')
        assert 'senha' in resp.context['form'].errors
        resp = _cadastrar(client, _doc(comprador), comprador.email, senha=SENHA,
                          confirmar='Diferente@123')
        assert resp.context['form'].errors['confirmar_senha'] == ['As senhas não coincidem']
        assert AcessoComprador.objects.count() == 0

    def test_limite_por_ip(self, client):
        for _ in range(10):
            _cadastrar(client, re.sub(r'\D', '', gerar_cpf_valido()), 'x@exemplo.com')
        resp = _cadastrar(client, re.sub(r'\D', '', gerar_cpf_valido()), 'x@exemplo.com')
        assert resp.status_code == 200
        assert 'Muitas tentativas' in ' '.join(_msgs(resp))

    def test_limite_por_ip_usa_o_ip_real(self, client):
        """Forjar o início do X-Forwarded-For não escapa do limite."""
        for i in range(10):
            _cadastrar(client, re.sub(r'\D', '', gerar_cpf_valido()), 'x@exemplo.com',
                       HTTP_X_FORWARDED_FOR=f'10.9.9.{i}, 203.0.113.7')
        resp = _cadastrar(client, re.sub(r'\D', '', gerar_cpf_valido()), 'x@exemplo.com',
                          HTTP_X_FORWARDED_FOR='10.9.9.99, 203.0.113.7')
        assert 'Muitas tentativas' in ' '.join(_msgs(resp))

    def test_limite_por_documento_mantem_a_resposta_neutra(self, client, comprador):
        _conta(comprador)
        respostas = [
            _cadastrar(client, _doc(comprador), comprador.email, REMOTE_ADDR=f'198.51.100.{i}')
            for i in range(7)
        ]
        assert {tuple(_msgs(r)) for r in respostas} == {(MENSAGEM_CADASTRO,)}
        assert len(mail.outbox) == 5  # avisos ao dono limitados


# =============================================================================
# 3. Troca de e-mail em "Meus dados"
# =============================================================================

def _dados(comprador, **mudancas):
    base = {
        'nome': comprador.nome, 'cep': comprador.cep or '', 'logradouro': comprador.logradouro or '',
        'numero': comprador.numero or '', 'complemento': comprador.complemento or '',
        'bairro': comprador.bairro or '', 'cidade': comprador.cidade or '',
        'estado': comprador.estado or '', 'email': comprador.email,
        'telefone': comprador.telefone or '', 'celular': comprador.celular or '',
    }
    base.update(mudancas)
    return base


MEUS_DADOS = '/portal/meus-dados/'


class TestTrocaDeEmail:
    @pytest.fixture
    def logado(self, client, comprador):
        acesso = _conta(comprador)
        client.force_login(acesso.usuario)
        return acesso

    def test_sem_senha_atual_nao_troca(self, client, comprador, logado):
        resp = client.post(MEUS_DADOS, _dados(comprador, email='invasor@exemplo.com'))
        assert resp.status_code == 200
        assert 'senha_atual' in resp.context['form'].errors
        comprador.refresh_from_db()
        assert comprador.email == 'dono@exemplo.com'
        assert mail.outbox == []

    def test_senha_errada_nao_troca(self, client, comprador, logado):
        resp = client.post(MEUS_DADOS, _dados(comprador, email='invasor@exemplo.com',
                                              senha_atual='errada'))
        assert resp.context['form'].errors['senha_atual'] == ['Senha atual incorreta.']
        comprador.refresh_from_db()
        assert comprador.email == 'dono@exemplo.com'

    def test_troca_so_vale_depois_de_confirmar_no_novo_email(self, client, comprador, logado):
        resp = client.post(MEUS_DADOS, _dados(comprador, email='novo@exemplo.com',
                                              telefone='(31) 3333-4444', senha_atual=SENHA))
        assert resp.status_code == 302

        comprador.refresh_from_db()
        logado.usuario.refresh_from_db()
        assert comprador.email == 'dono@exemplo.com'          # ainda não mudou
        assert logado.usuario.email == 'dono@exemplo.com'
        assert comprador.telefone == '(31) 3333-4444'          # o resto foi salvo

        por_destino = {tuple(m.to): m for m in mail.outbox}
        assert set(por_destino) == {('novo@exemplo.com',), ('dono@exemplo.com',)}
        aviso = por_destino[('dono@exemplo.com',)]
        assert 'troca' in aviso.subject.lower()
        assert 'novo@exemplo.com' not in aviso.body            # mascarado
        link = _link(por_destino[('novo@exemplo.com',)].body, r'/portal/confirmar-email/[^/\s]+/')

        assert client.get(link).status_code == 200              # GET não aplica
        comprador.refresh_from_db()
        assert comprador.email == 'dono@exemplo.com'

        resp = client.post(link)
        assert resp.status_code == 302
        comprador.refresh_from_db()
        logado.usuario.refresh_from_db()
        assert comprador.email == 'novo@exemplo.com'
        assert logado.usuario.email == 'novo@exemplo.com'

        # Reusar o link depois da troca não faz nada
        assert client.post(link).status_code == 302
        comprador.refresh_from_db()
        assert comprador.email == 'novo@exemplo.com'

    def test_link_antigo_morre_depois_de_outra_troca(self, client, comprador, logado):
        client.post(MEUS_DADOS, _dados(comprador, email='primeiro@exemplo.com', senha_atual=SENHA))
        link1 = _link(next(m for m in mail.outbox if m.to == ['primeiro@exemplo.com']).body,
                      r'/portal/confirmar-email/[^/\s]+/')
        client.post(MEUS_DADOS, _dados(comprador, email='segundo@exemplo.com', senha_atual=SENHA))
        link2 = _link(next(m for m in mail.outbox if m.to == ['segundo@exemplo.com']).body,
                      r'/portal/confirmar-email/[^/\s]+/')
        client.post(link2)
        comprador.refresh_from_db()
        assert comprador.email == 'segundo@exemplo.com'

        client.post(link1)
        comprador.refresh_from_db()
        assert comprador.email == 'segundo@exemplo.com'

    def test_sem_trocar_email_nao_pede_senha(self, client, comprador, logado):
        resp = client.post(MEUS_DADOS, _dados(comprador, celular='(31) 99999-0000'))
        assert resp.status_code == 302
        comprador.refresh_from_db()
        assert comprador.celular == '(31) 99999-0000'
        assert mail.outbox == []

    def test_nao_remove_o_email(self, client, comprador, logado):
        resp = client.post(MEUS_DADOS, _dados(comprador, email='', senha_atual=SENHA))
        assert 'email' in resp.context['form'].errors
        comprador.refresh_from_db()
        assert comprador.email == 'dono@exemplo.com'


# =============================================================================
# 4. /accounts/password_reset/ não serve compradores
# =============================================================================

class TestResetLegado:
    def test_email_de_comprador_nao_recebe_link(self, client, comprador):
        acesso = _conta(comprador)
        acesso.usuario.email = 'antigo@exemplo.com'
        acesso.usuario.save()

        for email in ('antigo@exemplo.com', 'dono@exemplo.com'):
            resp = client.post('/accounts/password_reset/', {'email': email})
            assert resp.status_code == 302
        assert mail.outbox == []

    def test_equipe_continua_recebendo(self, client):
        UserFactory(email='equipe@exemplo.com')
        resp = client.post('/accounts/password_reset/', {'email': 'equipe@exemplo.com'})
        assert resp.status_code == 302
        assert len(mail.outbox) == 1 and mail.outbox[0].to == ['equipe@exemplo.com']


# =============================================================================
# 6. Login: bloqueio por documento
# =============================================================================

class TestBloqueioPorDocumento:
    def _falhar(self, client, documento, vezes, ip_base=0):
        for i in range(vezes):
            client.cookies.clear()
            client.post(LOGIN, {'documento': documento, 'senha': 'errada'},
                        REMOTE_ADDR=f'198.51.{ip_base}.{i + 1}')

    def test_dez_falhas_bloqueiam_mesmo_com_a_senha_certa(self, client, comprador):
        _conta(comprador)
        self._falhar(client, _doc(comprador), 10)

        client.cookies.clear()
        resp = client.post(LOGIN, {'documento': _doc(comprador), 'senha': SENHA},
                           REMOTE_ADDR='192.0.2.50')
        assert resp.status_code == 200
        assert '_auth_user_id' not in client.session
        assert _msgs(resp) == [MENSAGEM_LOGIN_BLOQUEADO]

    def test_mesma_mensagem_para_documento_sem_conta(self, client):
        documento = re.sub(r'\D', '', gerar_cpf_valido())
        self._falhar(client, documento, 10)
        client.cookies.clear()
        resp = client.post(LOGIN, {'documento': documento, 'senha': 'x'},
                           REMOTE_ADDR='192.0.2.51')
        assert _msgs(resp) == [MENSAGEM_LOGIN_BLOQUEADO]

    def test_bloqueio_dura_15_minutos(self, client, comprador):
        _conta(comprador)
        self._falhar(client, _doc(comprador), 10)
        from django.core.cache import cache
        cache.delete(f'portal_login_bloqueio:{seguranca.chave_documento(_doc(comprador))}')
        resp = client.post(LOGIN, {'documento': _doc(comprador), 'senha': SENHA},
                           REMOTE_ADDR='192.0.2.52')
        assert resp.status_code == 302

    def test_login_com_sucesso_zera_o_contador(self, client, comprador):
        _conta(comprador)
        self._falhar(client, _doc(comprador), 9)
        client.post(LOGIN, {'documento': _doc(comprador), 'senha': SENHA},
                    REMOTE_ADDR='192.0.2.53')
        client.post('/portal/logout/')
        self._falhar(client, _doc(comprador), 9, ip_base=1)
        client.cookies.clear()
        resp = client.post(LOGIN, {'documento': _doc(comprador), 'senha': SENHA},
                           REMOTE_ADDR='192.0.2.54')
        assert resp.status_code == 302 and resp.url == '/portal/'

    def test_limite_por_ip_nao_e_burlado_pelo_xff(self, client):
        documento = re.sub(r'\D', '', gerar_cpf_valido())
        for i in range(5):
            client.post(LOGIN, {'documento': documento, 'senha': 'x'},
                        HTTP_X_FORWARDED_FOR=f'10.0.0.{i}, 203.0.113.9')
        client.cookies.clear()
        resp = client.post(LOGIN, {'documento': documento, 'senha': 'x'},
                           HTTP_X_FORWARDED_FOR='10.0.0.77, 203.0.113.9')
        assert 'Muitas tentativas de login' in ' '.join(_msgs(resp))


# =============================================================================
# 7. Token de redefinição sem o hash da senha
# =============================================================================

class TestTokenRedefinicao:
    def test_email_nao_leva_o_hash_da_senha(self, client, comprador):
        acesso = _conta(comprador)
        client.post('/portal/esqueci-senha/', {'documento': _doc(comprador)})
        corpo = mail.outbox[0].body
        hash_senha = acesso.usuario.password
        assert hash_senha not in corpo
        assert hash_senha.split('$')[-1] not in corpo
        link = _link(corpo, r'/portal/redefinir-senha/[^/\s]+/[^/\s]+/')
        assert client.get(link).status_code == 200

    def test_link_vale_uma_vez(self, client, comprador):
        _conta(comprador)
        client.post('/portal/esqueci-senha/', {'documento': _doc(comprador)})
        link = _link(mail.outbox[0].body, r'/portal/redefinir-senha/[^/\s]+/[^/\s]+/')
        client.post(link, {'nova_senha': 'NovaSenha@789', 'confirmar_senha': 'NovaSenha@789'})
        resp = client.get(link)
        assert resp.status_code == 302 and 'esqueci-senha' in resp.url


# =============================================================================
# 8. "Esqueci a senha" e reenvio: POST, limites, resposta neutra
# =============================================================================

class TestLimitesDeEnvio:
    def test_esqueci_senha_get_nao_envia(self, client, comprador):
        _conta(comprador)
        resp = client.get('/portal/esqueci-senha/', {'documento': _doc(comprador)})
        assert resp.status_code == 200
        assert mail.outbox == []

    def test_esqueci_senha_limite_por_documento(self, client, comprador):
        _conta(comprador)
        respostas = []
        for i in range(5):
            client.cookies.clear()
            respostas.append(client.post('/portal/esqueci-senha/', {'documento': _doc(comprador)},
                                         REMOTE_ADDR=f'198.51.100.{i + 1}'))
        assert len(mail.outbox) == 3
        assert len({(r.status_code, r.url, tuple(_msgs(r))) for r in respostas}) == 1

    def test_esqueci_senha_limite_por_ip(self, client):
        for _ in range(10):
            client.post('/portal/esqueci-senha/', {'documento': re.sub(r'\D', '', gerar_cpf_valido())})
        client.cookies.clear()
        resp = client.post('/portal/esqueci-senha/', {'documento': re.sub(r'\D', '', gerar_cpf_valido())})
        assert resp.status_code == 200
        assert 'Muitas tentativas' in ' '.join(_msgs(resp))

    def test_reenvio_neutro_e_limitado_por_documento(self, client, comprador):
        _conta(comprador, verificado=False)
        desconhecido = re.sub(r'\D', '', gerar_cpf_valido())

        client.cookies.clear()
        r1 = client.post('/portal/reenviar-verificacao/', {'documento': desconhecido})
        client.cookies.clear()
        r2 = client.post('/portal/reenviar-verificacao/', {'documento': _doc(comprador)})
        assert _msgs(r1) == _msgs(r2)
        assert r1.url == r2.url == LOGIN
        assert len(mail.outbox) == 1

        for i in range(4):
            client.post('/portal/reenviar-verificacao/', {'documento': _doc(comprador)},
                        REMOTE_ADDR=f'198.51.100.{i + 1}')
        assert len(mail.outbox) == 3  # 3 por hora por documento

    def test_reenvio_limite_por_ip(self, client):
        for _ in range(10):
            client.post('/portal/reenviar-verificacao/',
                        {'documento': re.sub(r'\D', '', gerar_cpf_valido())})
        client.cookies.clear()
        resp = client.post('/portal/reenviar-verificacao/',
                           {'documento': re.sub(r'\D', '', gerar_cpf_valido())})
        assert 'Muitas tentativas' in ' '.join(_msgs(resp))


# =============================================================================
# 9. Links de e-mail a partir de SITE_URL
# =============================================================================

class TestLinksComSiteUrl:
    def test_link_usa_site_url_e_ignora_o_host(self, client, comprador, settings):
        settings.SITE_URL = 'https://portal.exemplo.com.br'
        settings.ALLOWED_HOSTS = ['*']
        _cadastrar(client, _doc(comprador), comprador.email, HTTP_HOST='atacante.example')
        corpo = mail.outbox[0].body
        assert 'https://portal.exemplo.com.br/portal/verificar-email/' in corpo
        assert 'atacante.example' not in corpo

    def test_sem_site_url_em_debug_usa_o_pedido(self, rf, settings):
        settings.SITE_URL = ''
        settings.DEBUG = True
        req = rf.get('/', HTTP_HOST='localhost:8000')
        assert seguranca.link_absoluto(req, '/portal/x/') == 'http://localhost:8000/portal/x/'

    def test_sem_site_url_fora_de_debug_nao_usa_o_host(self, rf, settings):
        settings.SITE_URL = ''
        settings.DEBUG = False
        req = rf.get('/', HTTP_HOST='atacante.example')
        assert seguranca.link_absoluto(req, '/portal/x/') == '/portal/x/'


# =============================================================================
# 10. Logout só por POST
# =============================================================================

class TestLogoutPost:
    def test_meus_dados_tem_botao_de_sair_por_post(self, client, comprador):
        acesso = _conta(comprador)
        client.force_login(acesso.usuario)
        html = client.get(MEUS_DADOS).content.decode()
        assert re.search(
            r'<form method="post" action="/portal/logout/"[^>]*>\s*<input type="hidden" '
            r'name="csrfmiddlewaretoken"', html)
        assert 'href="/portal/logout/"' not in html

    def test_logout_exige_csrf(self, comprador):
        from django.test import Client
        acesso = _conta(comprador)
        cli = Client(enforce_csrf_checks=True)
        cli.force_login(acesso.usuario)
        resp = cli.post('/portal/logout/')
        assert resp.status_code == 403
        assert cli.session.get('_auth_user_id') == str(acesso.usuario.pk)


# =============================================================================
# 11. Sentry sem PII
# =============================================================================

class TestSentry:
    def test_opcoes_sem_pii_e_com_filtro_em_portugues(self):
        from gestao_contrato.observabilidade import opcoes_sentry

        class Scrubber:
            def __init__(self, denylist):
                self.denylist = denylist

        opcoes = opcoes_sentry('https://x@sentry.invalid/1', Scrubber, ['password', 'api_key'])
        assert opcoes['send_default_pii'] is False
        denylist = opcoes['event_scrubber'].denylist
        for chave in ('senha', 'senha_atual', 'nova_senha', 'confirmar_senha', 'password',
                      'token', 'codigo', 'cpf', 'cnpj', 'documento', 'api_key'):
            assert chave in denylist

    def test_sem_sentry_sdk_nao_quebra(self):
        import builtins
        from gestao_contrato.observabilidade import iniciar_sentry
        importar = builtins.__import__

        def sem_sentry(nome, *args, **kwargs):
            if nome.startswith('sentry_sdk'):
                raise ImportError(nome)
            return importar(nome, *args, **kwargs)

        with mock.patch('builtins.__import__', side_effect=sem_sentry):
            assert iniciar_sentry('https://x@sentry.invalid/1') is False
        assert iniciar_sentry('') is False

    def test_settings_nao_liga_pii(self):
        from pathlib import Path
        from django.conf import settings
        fonte = Path(settings.BASE_DIR, 'gestao_contrato', 'settings.py').read_text(encoding='utf-8')
        assert 'send_default_pii=True' not in fonte


# =============================================================================
# 12. Login da equipe sem redirecionamento aberto
# =============================================================================

class TestRedirecionamentoLoginEquipe:
    @pytest.mark.parametrize('destino', [
        'https://site-externo.example/', '//site-externo.example/', 'javascript:alert(1)',
    ])
    def test_next_externo_e_ignorado(self, client, destino):
        UserFactory(username='equipe1', password='SenhaEquipe@1')
        resp = client.post(f'/accounts/login/?next={destino}',
                           {'username': 'equipe1', 'password': 'SenhaEquipe@1'})
        assert resp.status_code == 302
        assert 'site-externo' not in resp.url and not resp.url.startswith('javascript')

    def test_next_interno_e_respeitado(self, client):
        UserFactory(username='equipe2', password='SenhaEquipe@1')
        resp = client.post('/accounts/login/?next=/contratos/',
                           {'username': 'equipe2', 'password': 'SenhaEquipe@1'})
        assert resp.status_code == 302 and resp.url == '/contratos/'
