"""
Acesso às APIs de conta bancária: seguem o AcessoUsuario da imobiliária.
  ver = acesso ativo · editar/criar = pode_editar · excluir = pode_excluir
  superusuário sempre pode; staff sozinho não (D30).
A conferência de conta em revisão (D03) exige, além disso, perfil ADMIN.
Dados fictícios.
"""
import json

import pytest
from django.urls import reverse

from core.models import AcessoUsuario, ContaBancaria, PerfilUsuario


@pytest.fixture
def cenario(db, django_user_model):
    from tests.fixtures.factories import ImobiliariaFactory
    minha = ImobiliariaFactory()
    outra = ImobiliariaFactory()
    u = django_user_model.objects.create_user(username='usuario-ficticio', password='x')
    acesso = AcessoUsuario.objects.create(usuario=u, contabilidade=minha.contabilidade,
                                          imobiliaria=minha, pode_editar=False,
                                          pode_excluir=False, ativo=True)
    kw = dict(banco='237', agencia='1234', conta='12345-6', carteira='09', ativo=True)
    return {
        'user': u, 'acesso': acesso, 'minha': minha, 'outra': outra,
        'conta_minha': ContaBancaria.objects.create(imobiliaria=minha, descricao='Minha fictícia', **kw),
        'conta_outra': ContaBancaria.objects.create(imobiliaria=outra, descricao='Outra fictícia', **kw),
    }


def _logar(client, c, editar=False, excluir=False):
    c['acesso'].pode_editar = editar
    c['acesso'].pode_excluir = excluir
    c['acesso'].save()
    client.force_login(c['user'])
    return client


def _post(client, nome, args=None, **dados):
    return client.post(reverse(f'core:{nome}', args=args or []), json.dumps(dados),
                       content_type='application/json')


def _payload(imob):
    return dict(imobiliaria_id=imob.pk, banco='237', descricao='Nova fictícia', agencia='1234',
                conta='12345-6', carteira='09', layout_cnab='CNAB_400')


class TestOutraImobiliaria:
    """Sem acesso à imobiliária: nada é lido nem alterado."""

    def test_listar(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        r = client.get(reverse('core:api_listar_contas', args=[cenario['outra'].pk]))
        assert r.status_code == 403
        assert 'Outra fictícia' not in r.content.decode()
        assert client.get(reverse('core:api_listar_contas',
                                  args=[cenario['minha'].pk])).status_code == 200

    def test_obter(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        r = client.get(reverse('core:api_obter_conta', args=[cenario['conta_outra'].pk]))
        assert r.status_code == 403
        assert '12345-6' not in r.content.decode()

    def test_criar(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        r = _post(client, 'api_criar_conta', **_payload(cenario['outra']))
        assert r.status_code == 403
        assert not ContaBancaria.objects.filter(descricao='Nova fictícia').exists()

    def test_atualizar(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        c = cenario['conta_outra']
        r = _post(client, 'api_atualizar_conta', [c.pk], descricao='Alterada', agencia='9999')
        assert r.status_code == 403
        c.refresh_from_db()
        assert (c.descricao, c.agencia) == ('Outra fictícia', '1234')

    def test_excluir(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        c = cenario['conta_outra']
        assert _post(client, 'api_excluir_conta', [c.pk]).status_code == 403
        c.refresh_from_db()
        assert c.ativo is True

    def test_boleto_api(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        c = cenario['conta_outra']
        assert _post(client, 'api_conta_boleto_api_recadastrar', [c.pk]).status_code == 403


class TestPermissoesNaPropriaImobiliaria:
    def test_so_leitura_ve_mas_nao_altera(self, client, cenario):
        _logar(client, cenario)
        c = cenario['conta_minha']
        assert client.get(reverse('core:api_obter_conta', args=[c.pk])).status_code == 200
        r = _post(client, 'api_atualizar_conta', [c.pk], descricao='Alterada')
        assert r.status_code == 403 and 'editar' in r.json()['message']
        assert _post(client, 'api_criar_conta', **_payload(cenario['minha'])).status_code == 403
        assert _post(client, 'api_excluir_conta', [c.pk]).status_code == 403
        assert _post(client, 'api_conta_boleto_api_recadastrar', [c.pk]).status_code == 403
        c.refresh_from_db()
        assert c.descricao == 'Minha fictícia' and c.ativo is True

    def test_pode_editar_cria_e_altera_mas_nao_exclui(self, client, cenario):
        _logar(client, cenario, editar=True)
        c = cenario['conta_minha']
        assert _post(client, 'api_atualizar_conta', [c.pk], descricao='Alterada').status_code == 200
        r = _post(client, 'api_criar_conta', **_payload(cenario['minha']))
        assert r.status_code == 200, r.content
        r = _post(client, 'api_excluir_conta', [c.pk])
        assert r.status_code == 403 and 'excluir' in r.json()['message']

    def test_pode_excluir(self, client, cenario):
        _logar(client, cenario, excluir=True)
        c = cenario['conta_minha']
        assert _post(client, 'api_excluir_conta', [c.pk]).status_code == 200
        c.refresh_from_db()
        assert c.ativo is False

    def test_acesso_inativo_bloqueia(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        cenario['acesso'].ativo = False
        cenario['acesso'].save()
        c = cenario['conta_minha']
        assert client.get(reverse('core:api_obter_conta', args=[c.pk])).status_code == 403


class TestPerfis:
    def test_staff_sem_acesso_nao_entra(self, client, django_user_model, cenario):
        """D30: staff não é administrador global."""
        s = django_user_model.objects.create_user(username='staff-ficticio', password='x',
                                                  is_staff=True)
        client.force_login(s)
        c = cenario['conta_minha']
        assert client.get(reverse('core:api_obter_conta', args=[c.pk])).status_code == 403
        assert client.get(reverse('core:api_listar_contas',
                                  args=[cenario['minha'].pk])).status_code == 403

    def test_superusuario_entra_em_qualquer_imobiliaria(self, client, django_user_model, cenario):
        su = django_user_model.objects.create_superuser(
            username='admin-ficticio', email='admin@exemplo.invalid', password='x')
        client.force_login(su)
        c = cenario['conta_outra']
        assert client.get(reverse('core:api_obter_conta', args=[c.pk])).status_code == 200
        assert _post(client, 'api_atualizar_conta', [c.pk], descricao='Alterada').status_code == 200

    def test_conta_inexistente_404(self, client, cenario):
        _logar(client, cenario, editar=True)
        assert client.get(reverse('core:api_obter_conta', args=[999999])).status_code == 404
        assert _post(client, 'api_atualizar_conta', [999999]).status_code == 404
        r = _post(client, 'api_criar_conta', **dict(_payload(cenario['minha']), imobiliaria_id=999999))
        assert r.status_code == 404


class TestConferenciaD03:
    def _pendente(self, cenario):
        c = cenario['conta_minha']
        ContaBancaria.objects.filter(pk=c.pk).update(revisao_pendente=True,
                                                     revisao_motivo='Motivo fictício.')
        return c

    def test_pode_editar_sem_perfil_admin_nao_conclui(self, client, cenario):
        _logar(client, cenario, editar=True)
        c = self._pendente(cenario)
        assert client.get(reverse('core:api_obter_conta',
                                  args=[c.pk])).json()['conta']['pode_conferir'] is False
        assert _post(client, 'api_atualizar_conta', [c.pk], revisao_conferida=True).status_code == 403
        c.refresh_from_db()
        assert c.revisao_pendente is True

    def test_staff_com_acesso_nao_conclui(self, client, cenario):
        cenario['user'].is_staff = True
        cenario['user'].save()
        _logar(client, cenario, editar=True)
        c = self._pendente(cenario)
        assert _post(client, 'api_atualizar_conta', [c.pk], revisao_conferida=True).status_code == 403

    def test_perfil_admin_com_acesso_conclui(self, client, cenario):
        perfil, _ = PerfilUsuario.objects.get_or_create(usuario=cenario['user'])
        perfil.papel = PerfilUsuario.PAPEL_ADMIN
        perfil.save()
        _logar(client, cenario, editar=True)
        c = self._pendente(cenario)
        assert _post(client, 'api_atualizar_conta', [c.pk], revisao_conferida=True).status_code == 200
        c.refresh_from_db()
        assert c.revisao_pendente is False

    def test_perfil_admin_de_outra_imobiliaria_nao_conclui(self, client, django_user_model, cenario):
        outro = django_user_model.objects.create_user(username='admin2-ficticio', password='x')
        perfil, _ = PerfilUsuario.objects.get_or_create(usuario=outro)
        perfil.papel = PerfilUsuario.PAPEL_ADMIN
        perfil.save()
        client.force_login(outro)
        c = self._pendente(cenario)
        assert _post(client, 'api_atualizar_conta', [c.pk], revisao_conferida=True).status_code == 403
        c.refresh_from_db()
        assert c.revisao_pendente is True
