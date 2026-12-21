"""
D34 (revisão 2) — validação do vínculo de cadastro no portal.

- Quem aprova, recusa ou revoga é o administrador da imobiliária responsável
  pelo cadastro vinculado. Staff, admin de outra imobiliária e usuário comum,
  não.
- O administrador global (superusuário) intervém só com justificativa; a
  intervenção fica marcada no registro e no log de auditoria.
- Registro: responsável, data/hora e motivo da aprovação, da recusa e da
  revogação (motivo obrigatório na recusa e na revogação).
- Lista de compradores: indicadores de cadastrados, com acesso ao portal e
  vínculos aguardando aprovação (com link), no escopo do usuário.
"""
import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import AcessoUsuario, LogAuditoria, PerfilUsuario
from portal_comprador import vinculos as svc
from portal_comprador.models import AcessoComprador, VinculoCadastroPortal as V
from tests.fixtures.factories import (
    CompradorFactory, ContratoFactory, ImobiliariaFactory, UserFactory,
)

pytestmark = pytest.mark.django_db

CPF = '111.222.333-44'


@pytest.fixture
def cenario():
    alfa = ImobiliariaFactory(nome='Imobiliaria Alfa')
    beta = ImobiliariaFactory(nome='Imobiliaria Beta', contabilidade=alfa.contabilidade)
    a = CompradorFactory(cpf=CPF, nome='Joao Alfa')
    b = CompradorFactory(cpf=CPF, nome='Joao Beta')
    ContratoFactory(comprador=a, imovel__imobiliaria=alfa)
    ContratoFactory(comprador=b, imovel__imobiliaria=beta)
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=a, usuario=UserFactory())
    return dict(alfa=alfa, beta=beta, a=a, b=b, acesso=acesso)


def _usuario(imobiliaria=None, admin=True, **kw):
    user = UserFactory(**kw)
    if imobiliaria is not None:
        AcessoUsuario.objects.create(usuario=user, contabilidade=imobiliaria.contabilidade,
                                     imobiliaria=imobiliaria)
    user.perfil.papel = PerfilUsuario.PAPEL_ADMIN if admin else PerfilUsuario.PAPEL_COMUM
    user.perfil.save()
    return user


def _superusuario():
    return _usuario(admin=True, is_superuser=True, is_staff=True)


def _pendente(c):
    return V.objects.create(acesso=c['acesso'], comprador=c['b'],
                            status=V.STATUS_AGUARDANDO_IMOBILIARIA)


def _verificado(c):
    return V.objects.create(acesso=c['acesso'], comprador=c['b'], status=V.STATUS_VERIFICADO,
                            metodo=V.METODO_CODIGO_EMAIL, verificado_em=timezone.now())


def _post(client, v, acao, motivo=None):
    dados = {} if motivo is None else {'motivo': motivo}
    return client.post(reverse('portal_gestao:decidir_vinculo', args=[v.pk, acao]), dados)


def _logs(v):
    return LogAuditoria.objects.filter(entidade='VinculoCadastroPortal', entidade_pk=v.pk)


# =============================================================================
# Quem pode aprovar, recusar e revogar
# =============================================================================

class TestQuemDecide:
    def test_admin_da_imobiliaria_do_cadastro_aprova_sem_motivo(self, client, cenario):
        v = _pendente(cenario)
        gestor = _usuario(cenario['beta'])
        client.force_login(gestor)
        _post(client, v, 'confirmar')
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO
        assert v.decidido_por == gestor and v.decidido_em
        assert v.decisao_intervencao_global is False
        assert v.motivo_decisao == ''

    @pytest.mark.parametrize('acao', ['confirmar', 'recusar', 'revogar'])
    def test_staff_sem_acesso_nao_decide(self, client, cenario, acao):
        """Staff (mesmo com perfil de administrador) não é administrador da imobiliária."""
        v = _verificado(cenario) if acao == 'revogar' else _pendente(cenario)
        status = v.status
        client.force_login(_usuario(admin=True, is_staff=True))
        assert client.get(reverse('portal_gestao:vinculos')).status_code == 404
        assert _post(client, v, acao, 'motivo qualquer').status_code == 404
        v.refresh_from_db()
        assert v.status == status
        assert not _logs(v).exists()

    def test_staff_com_acesso_mas_sem_perfil_admin_nao_decide(self, client, cenario):
        v = _pendente(cenario)
        client.force_login(_usuario(cenario['beta'], admin=False, is_staff=True))
        assert _post(client, v, 'confirmar').status_code == 404
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_IMOBILIARIA

    @pytest.mark.parametrize('acao', ['confirmar', 'recusar', 'revogar'])
    def test_admin_de_outra_imobiliaria_nao_decide(self, client, cenario, acao):
        v = _verificado(cenario) if acao == 'revogar' else _pendente(cenario)
        status = v.status
        client.force_login(_usuario(cenario['alfa']))
        assert _post(client, v, acao, 'motivo qualquer').status_code == 404
        v.refresh_from_db()
        assert v.status == status

    @pytest.mark.parametrize('acao', ['confirmar', 'recusar', 'revogar'])
    def test_usuario_comum_da_imobiliaria_nao_decide(self, client, cenario, acao):
        v = _verificado(cenario) if acao == 'revogar' else _pendente(cenario)
        status = v.status
        client.force_login(_usuario(cenario['beta'], admin=False))
        assert client.get(reverse('portal_gestao:vinculos')).status_code == 404
        assert _post(client, v, acao, 'motivo qualquer').status_code == 404
        v.refresh_from_db()
        assert v.status == status

    def test_servico_recusa_quem_nao_tem_papel(self, cenario):
        v = _pendente(cenario)
        for user in (_usuario(cenario['alfa']), _usuario(is_staff=True),
                     _usuario(cenario['beta'], admin=False)):
            with pytest.raises(svc.ErroVinculo):
                svc.decidir(v, user, confirmar=True, motivo='x')
            with pytest.raises(svc.ErroVinculo):
                svc.revogar_pela_gestao(v, user, 'x')
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_IMOBILIARIA

    def test_admin_com_acesso_inativo_nao_decide(self, client, cenario):
        v = _pendente(cenario)
        gestor = _usuario(cenario['beta'])
        AcessoUsuario.objects.filter(usuario=gestor).update(ativo=False)
        client.force_login(gestor)
        assert _post(client, v, 'confirmar').status_code == 404


# =============================================================================
# Motivo e registro
# =============================================================================

class TestRegistro:
    def test_recusa_sem_motivo_nao_grava(self, client, cenario):
        v = _pendente(cenario)
        client.force_login(_usuario(cenario['beta']))
        _post(client, v, 'recusar', '   ')
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_IMOBILIARIA
        assert not _logs(v).exists()

    def test_recusa_registra_responsavel_data_hora_e_motivo(self, client, cenario):
        v = _pendente(cenario)
        gestor = _usuario(cenario['beta'])
        client.force_login(gestor)
        antes = timezone.now()
        _post(client, v, 'recusar', 'Comprador não reconheceu o pedido')
        v.refresh_from_db()
        assert v.status == V.STATUS_RECUSADO
        assert v.decidido_por == gestor
        assert antes <= v.decidido_em <= timezone.now()
        assert v.motivo_decisao == 'Comprador não reconheceu o pedido'
        assert v.decisao_intervencao_global is False
        log = _logs(v).get()
        assert log.acao == 'VINCULO_PORTAL_RECUSADO' and log.usuario == gestor
        assert log.dados['intervencao_global'] is False
        assert log.dados['imobiliarias_administradas'] == [cenario['beta'].pk]

    def test_aprovacao_com_observacao_fica_registrada(self, client, cenario):
        v = _pendente(cenario)
        client.force_login(_usuario(cenario['beta']))
        _post(client, v, 'confirmar', 'Confirmado por telefone')
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO
        assert v.motivo_decisao == 'Confirmado por telefone'
        assert _logs(v).get().acao == 'VINCULO_PORTAL_APROVADO'

    def test_revogacao_exige_motivo_e_registra(self, client, cenario):
        v = _verificado(cenario)
        gestor = _usuario(cenario['beta'])
        client.force_login(gestor)
        _post(client, v, 'revogar', '')
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO
        _post(client, v, 'revogar', 'Comprador pediu o desligamento')
        v.refresh_from_db()
        assert v.status == V.STATUS_REVOGADO
        assert v.revogado_por == gestor and v.revogado_em
        assert v.motivo == 'Comprador pediu o desligamento'
        assert v.revogacao_intervencao_global is False
        assert _logs(v).get().acao == 'VINCULO_PORTAL_REVOGADO'
        assert svc.cadastros_da_conta(cenario['acesso']) == [cenario['a'].pk]

    def test_revogacao_depois_de_aprovada_mantem_registro_da_aprovacao(self, client, cenario):
        v = _pendente(cenario)
        gestor = _usuario(cenario['beta'])
        client.force_login(gestor)
        _post(client, v, 'confirmar', 'Conferido')
        _post(client, v, 'revogar', 'Contrato rescindido')
        v.refresh_from_db()
        assert v.status == V.STATUS_REVOGADO
        assert v.motivo_decisao == 'Conferido' and v.decidido_por == gestor
        assert v.motivo == 'Contrato rescindido' and v.revogado_por == gestor
        assert list(_logs(v).order_by('timestamp').values_list('acao', flat=True)) == [
            'VINCULO_PORTAL_APROVADO', 'VINCULO_PORTAL_REVOGADO']

    def test_tela_mostra_responsavel_data_hora_e_motivo(self, client, cenario):
        v = _pendente(cenario)
        gestor = _usuario(cenario['beta'], first_name='Maria', last_name='Gestora')
        client.force_login(gestor)
        _post(client, v, 'recusar', 'Documento divergente')
        html = client.get(reverse('portal_gestao:vinculos'), {'situacao': 'todos'}).content.decode()
        v.refresh_from_db()
        assert 'Recusado' in html and 'Maria Gestora' in html
        assert timezone.localtime(v.decidido_em).strftime('%d/%m/%Y às %H:%M') in html
        assert 'Motivo: Documento divergente' in html


# =============================================================================
# Intervenção do administrador global (superusuário)
# =============================================================================

class TestIntervencaoGlobal:
    @pytest.mark.parametrize('acao', ['confirmar', 'recusar', 'revogar'])
    def test_sem_justificativa_nao_grava(self, client, cenario, acao):
        v = _verificado(cenario) if acao == 'revogar' else _pendente(cenario)
        status = v.status
        client.force_login(_superusuario())
        resp = _post(client, v, acao, '')
        assert resp.status_code == 302
        v.refresh_from_db()
        assert v.status == status
        assert not _logs(v).exists()

    def test_aprovacao_com_justificativa_marca_intervencao_e_audita(self, client, cenario):
        v = _pendente(cenario)
        su = _superusuario()
        client.force_login(su)
        _post(client, v, 'confirmar', 'Imobiliária sem administrador ativo')
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO
        assert v.decidido_por == su and v.decidido_em
        assert v.decisao_intervencao_global is True
        assert v.motivo_decisao == 'Imobiliária sem administrador ativo'
        log = _logs(v).get()
        assert log.acao == 'VINCULO_PORTAL_APROVADO' and log.usuario == su
        assert log.dados['intervencao_global'] is True
        assert log.dados['motivo'] == 'Imobiliária sem administrador ativo'
        assert 'intervenção do administrador global' in log.descricao

    def test_recusa_e_revogacao_com_justificativa(self, client, cenario):
        su = _superusuario()
        client.force_login(su)
        v = _pendente(cenario)
        _post(client, v, 'recusar', 'Pedido fraudulento')
        v.refresh_from_db()
        assert v.status == V.STATUS_RECUSADO and v.decisao_intervencao_global
        v2 = _verificado(cenario)
        _post(client, v2, 'revogar', 'Ordem judicial')
        v2.refresh_from_db()
        assert v2.status == V.STATUS_REVOGADO and v2.revogacao_intervencao_global
        assert v2.revogado_por == su and v2.motivo == 'Ordem judicial'

    def test_tela_sinaliza_intervencao(self, client, cenario):
        v = _pendente(cenario)
        client.force_login(_superusuario())
        resp = client.get(reverse('portal_gestao:vinculos'))
        assert [x.pk for x in resp.context['vinculos']] == [v.pk]
        assert resp.context['vinculos'][0].intervencao_global is True
        assert 'justificativa obrigatória' in resp.content.decode()

    def test_superusuario_que_administra_a_imobiliaria_decide_como_local(self, client, cenario):
        v = _pendente(cenario)
        su = _usuario(cenario['beta'], is_superuser=True, is_staff=True)
        client.force_login(su)
        _post(client, v, 'confirmar')
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO and v.decisao_intervencao_global is False


# =============================================================================
# Indicadores na lista de compradores
# =============================================================================

class TestIndicadores:
    def _ind(self, client, user):
        client.force_login(user)
        resp = client.get(reverse('core:listar_compradores'))
        assert resp.status_code == 200
        return resp.context['indicadores'], resp.content.decode()

    def test_admin_da_beta_ve_so_o_proprio_escopo(self, client, cenario):
        _pendente(cenario)
        CompradorFactory(nome='Sem vinculo')  # fora de qualquer escopo
        ind, html = self._ind(client, _usuario(cenario['beta']))
        assert ind == {'cadastrados': 1, 'com_acesso_portal': 0, 'vinculos_pendentes': 1}
        assert 'Vínculos aguardando aprovação' in html
        assert reverse('portal_gestao:vinculos') + '?situacao=pendentes' in html

    def test_com_acesso_conta_vinculo_verificado(self, client, cenario):
        _verificado(cenario)
        ind, _ = self._ind(client, _usuario(cenario['beta']))
        assert ind['com_acesso_portal'] == 1 and ind['vinculos_pendentes'] == 0

    def test_conta_desativada_nao_conta_como_acesso(self, client, cenario):
        cenario['acesso'].ativo = False
        cenario['acesso'].save()
        ind, _ = self._ind(client, _usuario(cenario['alfa']))
        assert ind['cadastrados'] == 1 and ind['com_acesso_portal'] == 0

    def test_admin_da_alfa_nao_conta_pendencia_da_beta(self, client, cenario):
        _pendente(cenario)
        ind, _ = self._ind(client, _usuario(cenario['alfa']))
        assert ind == {'cadastrados': 1, 'com_acesso_portal': 1, 'vinculos_pendentes': 0}

    def test_usuario_comum_nao_ve_indicador_nem_atalho_de_vinculos(self, client, cenario):
        _pendente(cenario)
        ind, html = self._ind(client, _usuario(cenario['beta'], admin=False))
        assert ind['vinculos_pendentes'] is None
        assert ind['cadastrados'] == 1
        assert 'Compradores cadastrados' in html and 'Com acesso ao portal' in html
        assert 'Vínculos aguardando aprovação' not in html
        assert reverse('portal_gestao:vinculos') not in html

    def test_staff_sem_acesso_nao_ve_atalho_de_vinculos(self, client, cenario):
        _pendente(cenario)
        ind, html = self._ind(client, _usuario(admin=True, is_staff=True))
        assert ind['vinculos_pendentes'] is None
        assert reverse('portal_gestao:vinculos') not in html

    def test_superusuario_ve_todas_as_pendencias(self, client, cenario):
        _pendente(cenario)
        ind, html = self._ind(client, _superusuario())
        assert ind['vinculos_pendentes'] == 1
        assert ind['cadastrados'] == 2 and ind['com_acesso_portal'] == 1

    def test_nenhum_item_novo_no_menu(self, client, cenario):
        """O atalho fica na lista de compradores; nem o menu nem a busca de telas o trazem."""
        from core import navegacao
        _pendente(cenario)
        assert not any('portal_gestao' in t.rota or 'vinculos-portal' in t.rota for t in navegacao.TELAS)
        client.force_login(_usuario(cenario['beta']))
        html = client.get(reverse('core:dashboard')).content.decode()
        assert reverse('portal_gestao:vinculos') not in html
