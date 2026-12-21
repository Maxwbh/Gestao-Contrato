"""
HU-28 — decisões D10 a D13 e bug da revogação pela interface.

- D10: convite com validade própria (USER_INVITATION_TIMEOUT_HOURS, padrão
  72 h), uso único, reenvio invalida o anterior, expirado permite novo envio,
  data/hora de expiração visível; token nunca gravado em claro.
- D11: LogAuditoria com antes/depois estruturado, sem senha/token/credencial.
- D12: lista de usuários da tela de acessos restrita ao escopo (também no
  servidor).
- D13: o mesmo mecanismo de auditoria em todos os eventos de usuário/acesso,
  inclusive a tela independente de acessos.
- Bug da conferência: GET em "excluir acesso" dava 500 (TemplateDoesNotExist).
"""
import re
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.forms import AcessoUsuarioForm
from core.models import (AcessoUsuario, ConviteUsuario, LogAuditoria, PerfilUsuario,
                         registrar_auditoria, sanitizar_dados_auditoria)
from portal_comprador.models import AcessoComprador
from tests.fixtures.factories import (
    AcessoUsuarioFactory, CompradorFactory, ContabilidadeFactory, ImobiliariaFactory,
    SuperUserFactory, UserFactory,
)

User = get_user_model()
pytestmark = pytest.mark.django_db

SENHA = 'Contab@2026-xyz'


def _admin(user):
    user.perfil.papel = PerfilUsuario.PAPEL_ADMIN
    user.perfil.save()
    return user


@pytest.fixture
def cenario():
    cont = ContabilidadeFactory()
    im_a = ImobiliariaFactory(contabilidade=cont)
    im_b = ImobiliariaFactory(contabilidade=cont)
    gestor = _admin(UserFactory())
    AcessoUsuarioFactory(usuario=gestor, contabilidade=cont, imobiliaria=im_a)
    colega_b = UserFactory()
    AcessoUsuarioFactory(usuario=colega_b, contabilidade=cont, imobiliaria=im_b)
    return {'cont': cont, 'im_a': im_a, 'im_b': im_b, 'gestor': gestor, 'colega_b': colega_b}


def _token_do_email(mail):
    m = re.search(r'/convite/([^/\s]+)/', mail.body)
    assert m, mail.body
    return m.group(1)


def _criar_por_convite(client, cenario, email='novo@x.com'):
    client.force_login(cenario['gestor'])
    im_a = cenario['im_a']
    r = client.post(reverse('core:criar_usuario'), {
        'first_name': 'Novo', 'last_name': 'Usuário', 'email': email,
        'enviar_convite': 'on', f'imob_{im_a.id}': 'on', f'edit_{im_a.id}': 'on'})
    assert r.status_code == 302
    return User.objects.get(email=email)


def _pendente(cenario, email='pend@x.com'):
    u = UserFactory(email=email)
    u.set_unusable_password()
    u.save()
    AcessoUsuarioFactory(usuario=u, contabilidade=cenario['cont'], imobiliaria=cenario['im_a'])
    return u


# ═══════════════════════════════════════════════════════════════════════════
# D10 — convite
# ═══════════════════════════════════════════════════════════════════════════
class TestConvite:
    def test_token_nao_fica_em_claro(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        token = _token_do_email(mailoutbox[0])
        conv = ConviteUsuario.objects.get(usuario=u)
        assert conv.token_hash == ConviteUsuario.hash_token(token)
        assert token not in conv.token_hash
        for log in LogAuditoria.objects.all():
            assert token not in log.descricao
            assert token not in (log.dados_formatados or '')

    def test_validade_padrao_72h_e_independente_do_reset(self, client, cenario, mailoutbox,
                                                         settings):
        settings.PASSWORD_RESET_TIMEOUT = 60  # 1 min: não pode afetar o convite
        u = _criar_por_convite(client, cenario)
        conv = ConviteUsuario.objects.get(usuario=u)
        assert abs((conv.expira_em - conv.criado_em) - timedelta(hours=72)) < timedelta(seconds=5)

    def test_validade_configuravel(self, client, cenario, mailoutbox, settings):
        settings.USER_INVITATION_TIMEOUT_HOURS = 5
        u = _criar_por_convite(client, cenario)
        conv = ConviteUsuario.objects.get(usuario=u)
        assert abs((conv.expira_em - conv.criado_em) - timedelta(hours=5)) < timedelta(seconds=5)

    def test_email_e_mensagem_mostram_expiracao(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        conv = ConviteUsuario.objects.get(usuario=u)
        txt = timezone.localtime(conv.expira_em).strftime('%d/%m/%Y às %H:%M')
        assert txt in mailoutbox[0].body
        assert 'uma única vez' in mailoutbox[0].body
        r = client.get(reverse('core:listar_usuarios'))
        assert txt in ' '.join(str(m) for m in r.context['messages'])

    def test_lista_exibe_expiracao(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        conv = ConviteUsuario.objects.get(usuario=u)
        r = client.get(reverse('core:listar_usuarios'))
        html = r.content.decode()
        assert 'expira em ' + timezone.localtime(conv.expira_em).strftime('%d/%m/%Y %H:%M') in html

    def test_link_define_senha_e_e_de_uso_unico(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        token = _token_do_email(mailoutbox[0])
        client.logout()
        url = reverse('core:convite_definir_senha', args=[token])
        r = client.get(url)
        assert r.status_code == 200 and r.context['form'] is not None
        assert 'vale até' in r.content.decode()
        r = client.post(url, {'new_password1': SENHA, 'new_password2': SENHA})
        assert r.status_code == 302 and r.url == reverse('accounts:login')
        u.refresh_from_db()
        assert u.check_password(SENHA)
        assert ConviteUsuario.objects.get(usuario=u).usado_em is not None

        # Segundo uso: recusado, senha não muda.
        r = client.get(url)
        assert r.context['situacao'] == 'USADO' and r.context['form'] is None
        r = client.post(url, {'new_password1': 'Outra@Senha-987', 'new_password2': 'Outra@Senha-987'})
        assert r.status_code == 400
        u.refresh_from_db()
        assert u.check_password(SENHA)

    def test_expirado_recusa_e_mostra_data(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        token = _token_do_email(mailoutbox[0])
        conv = ConviteUsuario.objects.get(usuario=u)
        conv.expira_em = timezone.now() - timedelta(minutes=1)
        conv.save()
        client.logout()
        url = reverse('core:convite_definir_senha', args=[token])
        r = client.get(url)
        assert r.context['situacao'] == 'EXPIRADO'
        assert 'expirou em' in r.content.decode()
        assert 'novo envio' in r.content.decode()
        r = client.post(url, {'new_password1': SENHA, 'new_password2': SENHA})
        assert r.status_code == 400
        u.refresh_from_db()
        assert not u.has_usable_password()

    def test_reenvio_invalida_anterior(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        antigo = _token_do_email(mailoutbox[0])
        client.post(reverse('core:reenviar_convite_usuario', args=[u.pk]))
        novo = _token_do_email(mailoutbox[1])
        assert novo != antigo
        client.logout()
        r = client.get(reverse('core:convite_definir_senha', args=[antigo]))
        assert r.context['situacao'] == 'SUBSTITUIDO'
        r = client.post(reverse('core:convite_definir_senha', args=[antigo]),
                        {'new_password1': SENHA, 'new_password2': SENHA})
        assert r.status_code == 400
        r = client.post(reverse('core:convite_definir_senha', args=[novo]),
                        {'new_password1': SENHA, 'new_password2': SENHA})
        assert r.status_code == 302
        u.refresh_from_db()
        assert u.check_password(SENHA)

    def test_expirado_permite_novo_envio(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        ConviteUsuario.objects.filter(usuario=u).update(
            expira_em=timezone.now() - timedelta(hours=1))
        r = client.get(reverse('core:listar_usuarios'))
        html = r.content.decode()
        assert 'Convite expirado' in html
        assert reverse('core:reenviar_convite_usuario', args=[u.pk]) in html
        client.post(reverse('core:reenviar_convite_usuario', args=[u.pk]))
        novo = _token_do_email(mailoutbox[-1])
        assert ConviteUsuario.localizar(novo).esta_valido

    def test_reenvio_recusado_para_quem_ja_tem_senha(self, client, cenario, mailoutbox):
        u = UserFactory()
        AcessoUsuarioFactory(usuario=u, contabilidade=cenario['cont'], imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        client.post(reverse('core:reenviar_convite_usuario', args=[u.pk]))
        assert len(mailoutbox) == 0
        assert not ConviteUsuario.objects.filter(usuario=u).exists()

    def test_conta_desativada_nao_usa_convite(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        token = _token_do_email(mailoutbox[0])
        User.objects.filter(pk=u.pk).update(is_active=False)
        client.logout()
        r = client.post(reverse('core:convite_definir_senha', args=[token]),
                        {'new_password1': SENHA, 'new_password2': SENHA})
        assert r.status_code == 400
        u.refresh_from_db()
        assert not u.has_usable_password()

    def test_token_inexistente(self, client):
        r = client.get(reverse('core:convite_definir_senha', args=['nao-existe']))
        assert r.status_code == 200 and r.context['situacao'] == 'INVALIDO'
        assert 'inválido' in r.content.decode()


# ═══════════════════════════════════════════════════════════════════════════
# D11 — antes/depois sem segredo
# ═══════════════════════════════════════════════════════════════════════════
class TestAuditoriaAntesDepois:
    def test_sanitizar_remove_chaves_sensiveis(self):
        limpo = sanitizar_dados_auditoria({
            'senha': 'x', 'password': 'y', 'token': 'z', 'credencial': 'w',
            'depois': {'nova_senha': 'k', 'pode_editar': True, 'api_token': 't'},
            'lista': [{'secret': 's', 'ok': 1}],
        })
        assert limpo == {'depois': {'pode_editar': True}, 'lista': [{'ok': 1}]}

    def test_registrar_preenche_acao_e_responsavel(self, cenario):
        registrar_auditoria(cenario['gestor'], 'ACESSO_ALTERADO', dados={
            'usuario_id': 1, 'imobiliaria_id': 2, 'antes': {'senha': 'x'}, 'depois': {}})
        log = LogAuditoria.objects.get()
        assert log.dados['acao'] == 'ACESSO_ALTERADO'
        assert log.dados['responsavel_id'] == cenario['gestor'].pk
        assert log.dados['antes'] == {}

    def test_alteracao_registra_antes_e_depois(self, client, cenario):
        alvo = UserFactory()
        ac = AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                                  imobiliaria=cenario['im_a'], pode_editar=False,
                                  pode_excluir=False)
        client.force_login(cenario['gestor'])
        r = client.post(reverse('core:editar_acesso', args=[ac.pk]), {
            'usuario': alvo.pk, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_a'].pk, 'pode_editar': 'on'})
        assert r.status_code == 302
        log = LogAuditoria.objects.get(acao='ACESSO_ALTERADO')
        d = log.dados
        assert set(d) == {'acao', 'usuario_id', 'imobiliaria_id', 'antes', 'depois',
                          'responsavel_id'}
        assert d['usuario_id'] == alvo.pk and d['imobiliaria_id'] == cenario['im_a'].pk
        assert d['responsavel_id'] == cenario['gestor'].pk
        assert d['antes']['pode_editar'] is False and d['depois']['pode_editar'] is True
        assert d['antes']['pode_excluir'] is False and d['depois']['pode_excluir'] is False
        assert log.entidade == 'AcessoUsuario' and log.entidade_pk == ac.pk

    def test_nenhum_segredo_nos_registros(self, client, cenario, mailoutbox):
        client.force_login(cenario['gestor'])
        im_a = cenario['im_a']
        client.post(reverse('core:criar_usuario'), {
            'first_name': 'Ana', 'last_name': 'R', 'email': 'ana@x.com',
            'senha1': SENHA, 'senha2': SENHA, f'imob_{im_a.id}': 'on'})
        u = _criar_por_convite(client, cenario)
        client.post(reverse('core:reenviar_convite_usuario', args=[u.pk]))
        tokens = [_token_do_email(m) for m in mailoutbox]
        assert LogAuditoria.objects.filter(dados__isnull=False).count() >= 5
        for log in LogAuditoria.objects.all():
            texto = log.descricao + (log.dados_formatados or '')
            assert SENHA not in texto
            assert 'pbkdf2' not in texto
            for t in tokens:
                assert t not in texto
            assert not re.search(r'"[^"]*(senha|password|token|credencial)[^"]*":',
                                 log.dados_formatados or '', re.I)


# ═══════════════════════════════════════════════════════════════════════════
# D12 — lista de usuários na tela de acessos
# ═══════════════════════════════════════════════════════════════════════════
@pytest.fixture
def populacao(cenario):
    c = cenario
    ativo = UserFactory(username='ativo_a')
    AcessoUsuarioFactory(usuario=ativo, contabilidade=c['cont'], imobiliaria=c['im_a'])
    pendente = _pendente(c)
    desativado = UserFactory(username='desat_a', is_active=False)
    AcessoUsuarioFactory(usuario=desativado, contabilidade=c['cont'], imobiliaria=c['im_a'])
    su = SuperUserFactory(username='super_a')
    AcessoUsuarioFactory(usuario=su, contabilidade=c['cont'], imobiliaria=c['im_a'])
    comprador = User.objects.create_user('comprador_x', 'comp@x.com', 'x')
    AcessoComprador.objects.create(email_verificado=True, comprador=CompradorFactory(), usuario=comprador)
    sem_vinculo = UserFactory(username='solto')
    return {'ativo': ativo, 'pendente': pendente, 'desativado': desativado, 'su': su,
            'comprador': comprador, 'outro': c['colega_b'], 'sem_vinculo': sem_vinculo}


class TestListaUsuariosAcessos:
    def test_form_admin_local(self, cenario, populacao):
        p = populacao
        form = AcessoUsuarioForm(cadastrador=cenario['gestor'])
        ids = set(form.fields['usuario'].queryset.values_list('pk', flat=True))
        assert p['ativo'].pk in ids and p['pendente'].pk in ids
        for chave in ('desativado', 'su', 'comprador', 'outro', 'sem_vinculo'):
            assert p[chave].pk not in ids, chave
        rotulos = dict((str(k.value) if hasattr(k, 'value') else str(k), v)
                       for k, v in form.fields['usuario'].choices)
        assert 'convite pendente' in rotulos[str(p['pendente'].pk)]

    def test_form_admin_global(self, populacao):
        p = populacao
        form = AcessoUsuarioForm(cadastrador=UserFactory(is_staff=True, is_superuser=True))
        ids = set(form.fields['usuario'].queryset.values_list('pk', flat=True))
        assert {p['ativo'].pk, p['pendente'].pk, p['su'].pk, p['outro'].pk,
                p['sem_vinculo'].pk} <= ids
        assert p['comprador'].pk not in ids and p['desativado'].pk not in ids

    def test_servidor_recusa_usuario_fora_da_lista(self, client, cenario, populacao):
        client.force_login(cenario['gestor'])
        for chave in ('outro', 'su', 'desativado', 'sem_vinculo'):
            alvo = populacao[chave]
            r = client.post(reverse('core:criar_acesso'), {
                'usuario': alvo.pk, 'contabilidade': cenario['cont'].pk,
                'imobiliaria': cenario['im_a'].pk, 'pode_editar': 'on'})
            assert r.status_code == 200 and 'usuario' in r.context['form'].errors, chave
        assert not AcessoUsuario.objects.filter(
            usuario=populacao['outro'], imobiliaria=cenario['im_a']).exists()

    def test_tela_de_acessos_filtra(self, client, cenario, populacao):
        p = populacao
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:listar_acessos'))
        ids = {u.pk for u in r.context['usuarios']}
        assert p['ativo'].pk in ids and p['pendente'].pk in ids
        for chave in ('desativado', 'su', 'comprador', 'outro'):
            assert p[chave].pk not in ids, chave
        donos = {a.usuario_id for a in r.context['acessos']}
        assert p['desativado'].pk not in donos and p['su'].pk not in donos
        assert 'convite pendente' in r.content.decode()

    def test_desativados_so_quando_pedido(self, client, cenario, populacao):
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:listar_acessos'), {'desativados': '1'})
        assert populacao['desativado'].pk in {u.pk for u in r.context['usuarios']}
        assert populacao['su'].pk not in {u.pk for u in r.context['usuarios']}

    def test_filtro_usuario_invalido_nao_quebra(self, client, cenario):
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:listar_acessos'), {'usuario': 'abc'})
        assert r.status_code == 200 and list(r.context['acessos']) == []

    def test_api_superusuario_404_para_admin_local(self, client, cenario, populacao):
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:api_acessos_usuario', args=[populacao['su'].pk]))
        assert r.status_code == 404

    def test_api_exige_admin(self, client, cenario, populacao):
        comum = UserFactory()
        AcessoUsuarioFactory(usuario=comum, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_a'])
        client.force_login(comum)
        r = client.get(reverse('core:api_acessos_usuario', args=[populacao['ativo'].pk]))
        assert r.status_code == 403


# ═══════════════════════════════════════════════════════════════════════════
# D13 — cada evento auditado com o mesmo mecanismo
# ═══════════════════════════════════════════════════════════════════════════
class TestEventosAuditados:
    def test_criacao_e_concessao_no_cadastro(self, client, cenario, mailoutbox):
        u = _criar_por_convite(client, cenario)
        criado = LogAuditoria.objects.get(acao='USUARIO_CRIADO')
        assert criado.dados['usuario_id'] == u.pk and criado.dados['antes'] is None
        assert criado.dados['depois']['email'] == u.email
        assert criado.dados['depois']['acessos'][0]['imobiliaria_id'] == cenario['im_a'].pk
        conc = LogAuditoria.objects.get(acao='ACESSO_CONCEDIDO')
        ac = AcessoUsuario.objects.get(usuario=u)
        assert conc.entidade == 'AcessoUsuario' and conc.entidade_pk == ac.pk
        assert conc.dados['antes'] is None and conc.dados['depois']['pode_editar'] is True
        env = LogAuditoria.objects.get(acao='CONVITE_ENVIADO')
        conv = ConviteUsuario.objects.get(usuario=u)
        assert env.entidade == 'ConviteUsuario' and env.entidade_pk == conv.pk
        assert env.dados['depois']['convite_id'] == conv.pk
        assert env.dados['depois']['expira_em']

    def test_concessao_pela_tela_de_acessos(self, client, cenario):
        alvo = UserFactory()
        AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_a'])
        staff = UserFactory(is_staff=True, is_superuser=True)
        client.force_login(staff)
        r = client.post(reverse('core:criar_acesso'), {
            'usuario': alvo.pk, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_b'].pk, 'pode_editar': 'on'})
        assert r.status_code == 302
        ac = AcessoUsuario.objects.get(usuario=alvo, imobiliaria=cenario['im_b'])
        log = LogAuditoria.objects.get(acao='ACESSO_CONCEDIDO')
        assert log.usuario == staff and log.entidade_pk == ac.pk
        assert log.dados['depois'] == {
            'usuario_id': alvo.pk, 'contabilidade_id': cenario['cont'].pk,
            'imobiliaria_id': cenario['im_b'].pk, 'pode_editar': True,
            'pode_excluir': False, 'pode_atender_whatsapp': False, 'ativo': True}

    def test_edicao_sem_mudanca_nao_registra(self, client, cenario):
        alvo = UserFactory()
        ac = AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                                  imobiliaria=cenario['im_a'], pode_editar=True)
        client.force_login(cenario['gestor'])
        client.post(reverse('core:editar_acesso', args=[ac.pk]), {
            'usuario': alvo.pk, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_a'].pk, 'pode_editar': 'on'})
        assert not LogAuditoria.objects.filter(acao='ACESSO_ALTERADO').exists()

    def test_revogacao(self, client, cenario):
        alvo = UserFactory()
        ac = AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                                  imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        client.post(reverse('core:excluir_acesso', args=[ac.pk]))
        log = LogAuditoria.objects.get(acao='ACESSO_REVOGADO')
        assert log.dados['antes']['ativo'] is True and log.dados['depois']['ativo'] is False
        assert log.dados['usuario_id'] == alvo.pk
        assert log.dados['imobiliaria_id'] == cenario['im_a'].pk

    def test_desativacao(self, client, cenario):
        alvo = UserFactory()
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        client.post(reverse('core:desativar_usuario', args=[alvo.pk]))
        log = LogAuditoria.objects.get(acao='USUARIO_DESATIVADO')
        assert log.dados['antes'] == {'is_active': True}
        assert log.dados['depois'] == {'is_active': False}

    def test_reativacao(self, client, cenario):
        alvo = UserFactory(is_active=False)
        staff = UserFactory(is_staff=True, is_superuser=True)
        client.force_login(staff)
        r = client.get(reverse('core:listar_usuarios'))
        assert reverse('core:reativar_usuario', args=[alvo.pk]) in r.content.decode()
        client.post(reverse('core:reativar_usuario', args=[alvo.pk]))
        alvo.refresh_from_db()
        assert alvo.is_active is True
        log = LogAuditoria.objects.get(acao='USUARIO_REATIVADO')
        assert log.usuario == staff and log.entidade_pk == alvo.pk
        assert log.dados['antes'] == {'is_active': False}
        assert log.dados['depois'] == {'is_active': True}

    def test_reativacao_so_admin_global(self, client, cenario):
        alvo = UserFactory(is_active=False)
        AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        r = client.post(reverse('core:reativar_usuario', args=[alvo.pk]))
        assert r.status_code == 403
        alvo.refresh_from_db()
        assert alvo.is_active is False
        assert not LogAuditoria.objects.filter(acao='USUARIO_REATIVADO').exists()

    def test_staff_nao_reativa_superuser(self, client):
        su = SuperUserFactory(is_active=False)
        client.force_login(UserFactory(is_staff=True))
        assert client.post(reverse('core:reativar_usuario', args=[su.pk])).status_code == 403
        su.refresh_from_db()
        assert su.is_active is False

    def test_reenvio_de_convite(self, client, cenario, mailoutbox):
        u = _pendente(cenario)
        client.force_login(cenario['gestor'])
        client.post(reverse('core:reenviar_convite_usuario', args=[u.pk]))
        primeiro = ConviteUsuario.objects.get(usuario=u)
        client.post(reverse('core:reenviar_convite_usuario', args=[u.pk]))
        logs = list(LogAuditoria.objects.filter(acao='CONVITE_REENVIADO').order_by('pk'))
        assert len(logs) == 2
        assert logs[1].dados['antes'] == {'convites_pendentes': [primeiro.pk]}
        assert logs[1].dados['depois']['convites_invalidados'] == [primeiro.pk]
        assert logs[1].dados['usuario_id'] == u.pk


# ═══════════════════════════════════════════════════════════════════════════
# Bug da conferência (HU-28): revogar pela interface dava erro 500
# ═══════════════════════════════════════════════════════════════════════════
class TestRevogarPelaInterface:
    def test_get_mostra_confirmacao_sem_revogar(self, client, cenario):
        alvo = UserFactory()
        ac = AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                                  imobiliaria=cenario['im_a'])
        client.raise_request_exception = True
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:excluir_acesso', args=[ac.pk]))
        assert r.status_code == 200
        html = r.content.decode()
        assert cenario['im_a'].nome in html and 'Revogar acesso' in html
        ac.refresh_from_db()
        assert ac.ativo is True

    def test_confirmacao_avisa_ultimo_admin(self, client, cenario):
        ac = AcessoUsuario.objects.get(usuario=cenario['gestor'])
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.get(reverse('core:excluir_acesso', args=[ac.pk]))
        assert r.status_code == 200 and 'último administrador' in r.content.decode()

    def test_get_fora_do_escopo_404(self, client, cenario):
        ac_b = AcessoUsuario.objects.get(usuario=cenario['colega_b'])
        client.force_login(cenario['gestor'])
        assert client.get(reverse('core:excluir_acesso', args=[ac_b.pk])).status_code == 404
