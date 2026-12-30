"""
Acesso às telas e APIs de imobiliária pelo AcessoUsuario.
  ver = acesso ativo · editar = pode_editar · desativar = pode_excluir
  criar = numa contabilidade do usuário · superusuário: total; staff não (D30).
Dados fictícios.
"""
import json

import pytest
from django.urls import reverse

from core.models import AcessoUsuario, Imobiliaria


@pytest.fixture
def cenario(db, django_user_model):
    from tests.fixtures.factories import ImobiliariaFactory
    minha = ImobiliariaFactory(nome='Imobiliária Minha Fictícia')
    outra = ImobiliariaFactory(nome='Imobiliária Outra Fictícia')
    u = django_user_model.objects.create_user(username='usuario-ficticio', password='x')
    acesso = AcessoUsuario.objects.create(usuario=u, contabilidade=minha.contabilidade,
                                          imobiliaria=minha, pode_editar=False,
                                          pode_excluir=False, ativo=True)
    return {'user': u, 'acesso': acesso, 'minha': minha, 'outra': outra}


def _logar(client, c, editar=False, excluir=False):
    c['acesso'].pode_editar = editar
    c['acesso'].pode_excluir = excluir
    c['acesso'].save()
    client.force_login(c['user'])
    return client


def _json(client, metodo, rota, args=None, **dados):
    return getattr(client, metodo)(reverse(f'core:{rota}', args=args or []), json.dumps(dados),
                                   content_type='application/json')


class TestTelas:
    def test_lista_so_mostra_as_do_usuario(self, client, cenario):
        _logar(client, cenario)
        html = client.get(reverse('core:listar_imobiliarias')).content.decode()
        assert 'Imobiliária Minha Fictícia' in html
        assert 'Imobiliária Outra Fictícia' not in html

    def test_lista_botoes_conforme_permissao(self, client, cenario):
        _logar(client, cenario)
        html = client.get(reverse('core:listar_imobiliarias')).content.decode()
        # Decisão de 30/12/2026: o excluir aparece em cinza, desativado
        assert 'aria-label="Excluir Imobiliária Minha Fictícia" aria-disabled="true" data-somente-leitura=' in html
        assert 'aria-label="Ver Imobiliária Minha Fictícia"' in html
        _logar(client, cenario, editar=True, excluir=True)
        html = client.get(reverse('core:listar_imobiliarias')).content.decode()
        assert 'aria-label="Excluir Imobiliária Minha Fictícia"\n' in html
        assert 'aria-label="Editar Imobiliária Minha Fictícia"' in html

    def test_nome_com_apostrofo_nao_entra_em_onclick(self, client, cenario):
        cenario['minha'].nome = "Imobiliária D'Ávila Fictícia');alert(1);//"
        cenario['minha'].save()
        _logar(client, cenario, editar=True, excluir=True)
        html = client.get(reverse('core:listar_imobiliarias')).content.decode()
        assert 'confirmarExclusao(\'' not in html
        assert 'data-nome="Imobiliária D&#x27;Ávila Fictícia&#x27;);alert(1);//"' in html

    def test_editar_outra_imobiliaria_403(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        url = reverse('core:editar_imobiliaria', args=[cenario['outra'].pk])
        assert client.get(url).status_code == 403
        assert client.post(url, {'nome': 'Invadida'}).status_code == 403
        cenario['outra'].refresh_from_db()
        assert cenario['outra'].nome == 'Imobiliária Outra Fictícia'

    def test_so_leitura_abre_sem_salvar(self, client, cenario):
        _logar(client, cenario)
        url = reverse('core:editar_imobiliaria', args=[cenario['minha'].pk])
        r = client.get(url)
        assert r.status_code == 200
        html = r.content.decode()
        assert 'acesso somente de leitura' in html
        assert 'Salvar Imobiliária' not in html
        assert '<fieldset class="imobiliaria-campos" disabled>' in html
        assert client.post(url, {'nome': 'Alterada'}).status_code == 403

    def test_pode_editar_mostra_salvar(self, client, cenario):
        _logar(client, cenario, editar=True)
        html = client.get(reverse('core:editar_imobiliaria',
                                  args=[cenario['minha'].pk])).content.decode()
        assert 'Salvar Imobiliária' in html and 'somente de leitura' not in html

    def test_excluir_exige_pode_excluir(self, client, cenario):
        _logar(client, cenario, editar=True)
        url = reverse('core:excluir_imobiliaria', args=[cenario['minha'].pk])
        assert client.post(url).status_code == 403
        cenario['minha'].refresh_from_db()
        assert cenario['minha'].ativo is True
        _logar(client, cenario, excluir=True)
        assert client.post(url).status_code == 302
        cenario['minha'].refresh_from_db()
        assert cenario['minha'].ativo is False

    def test_excluir_outra_403(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        url = reverse('core:excluir_imobiliaria', args=[cenario['outra'].pk])
        assert client.post(url).status_code == 403
        cenario['outra'].refresh_from_db()
        assert cenario['outra'].ativo is True

    def test_nova_so_lista_contabilidades_do_usuario(self, client, cenario):
        _logar(client, cenario, editar=True)
        r = client.get(reverse('core:criar_imobiliaria'))
        qs = r.context['form'].fields['contabilidade'].queryset
        assert list(qs) == [cenario['minha'].contabilidade]
        r = client.post(reverse('core:criar_imobiliaria'),
                        {'contabilidade': cenario['outra'].contabilidade.pk, 'nome': 'Nova Fictícia'})
        assert 'contabilidade' in r.context['form'].errors
        assert not Imobiliaria.objects.filter(nome='Nova Fictícia').exists()

    def test_staff_sem_acesso_nao_ve(self, client, django_user_model, cenario):
        s = django_user_model.objects.create_user(username='staff-ficticio', password='x', is_staff=True)
        client.force_login(s)
        html = client.get(reverse('core:listar_imobiliarias')).content.decode()
        assert 'Imobiliária Minha Fictícia' not in html
        assert client.get(reverse('core:editar_imobiliaria',
                                  args=[cenario['minha'].pk])).status_code == 403

    def test_superusuario_ve_todas(self, client, django_user_model, cenario):
        su = django_user_model.objects.create_superuser(
            username='admin-ficticio', email='admin@exemplo.invalid', password='x')
        client.force_login(su)
        html = client.get(reverse('core:listar_imobiliarias')).content.decode()
        assert 'Imobiliária Minha Fictícia' in html and 'Imobiliária Outra Fictícia' in html
        assert client.get(reverse('core:editar_imobiliaria',
                                  args=[cenario['outra'].pk])).status_code == 200


class TestApis:
    def test_lista_so_do_usuario(self, client, cenario):
        _logar(client, cenario)
        nomes = [i['nome'] for i in client.get(reverse('core:api_imobiliarias')).json()['imobiliarias']]
        assert nomes == ['Imobiliária Minha Fictícia']
        nomes = [i['nome'] for i in client.get(reverse('core:api_imobiliarias'),
                                              {'q': 'Outra'}).json()['imobiliarias']]
        assert nomes == []

    def test_detalhe(self, client, cenario):
        _logar(client, cenario)
        assert client.get(reverse('core:api_imobiliaria_detalhe',
                                  args=[cenario['minha'].pk])).status_code == 200
        r = client.get(reverse('core:api_imobiliaria_detalhe', args=[cenario['outra'].pk]))
        assert r.status_code == 403 and 'Outra' not in r.content.decode()

    def test_atualizar(self, client, cenario):
        _logar(client, cenario)
        assert _json(client, 'patch', 'api_imobiliaria_atualizar', [cenario['minha'].pk],
                     nome='Alterada').status_code == 403
        _logar(client, cenario, editar=True)
        assert _json(client, 'patch', 'api_imobiliaria_atualizar', [cenario['minha'].pk],
                     nome='Alterada Fictícia').status_code == 200
        assert _json(client, 'patch', 'api_imobiliaria_atualizar', [cenario['outra'].pk],
                     nome='Invadida').status_code == 403
        cenario['outra'].refresh_from_db()
        assert cenario['outra'].nome == 'Imobiliária Outra Fictícia'

    def test_desativar_pela_atualizacao_exige_pode_excluir(self, client, cenario):
        _logar(client, cenario, editar=True)
        r = _json(client, 'patch', 'api_imobiliaria_atualizar', [cenario['minha'].pk], ativo=False)
        assert r.status_code == 403
        cenario['minha'].refresh_from_db()
        assert cenario['minha'].ativo is True

    def test_excluir(self, client, cenario):
        _logar(client, cenario, editar=True)
        assert client.delete(reverse('core:api_imobiliaria_excluir',
                                     args=[cenario['minha'].pk])).status_code == 403
        _logar(client, cenario, excluir=True)
        assert client.delete(reverse('core:api_imobiliaria_excluir',
                                     args=[cenario['outra'].pk])).status_code == 403
        assert client.delete(reverse('core:api_imobiliaria_excluir',
                                     args=[cenario['minha'].pk])).status_code == 200

    def test_criar_so_na_propria_contabilidade_e_ganha_acesso(self, client, cenario):
        _logar(client, cenario, editar=True)
        r = _json(client, 'post', 'api_imobiliarias',
                  contabilidade_id=cenario['outra'].contabilidade.pk, nome='Intrusa Fictícia')
        assert r.status_code == 403
        assert not Imobiliaria.objects.filter(nome='Intrusa Fictícia').exists()
        r = _json(client, 'post', 'api_imobiliarias',
                  contabilidade_id=cenario['minha'].contabilidade.pk, nome='Nova Fictícia',
                  cnpj='')
        assert r.status_code == 201, r.content
        nova = Imobiliaria.objects.get(nome='Nova Fictícia')
        assert AcessoUsuario.objects.filter(usuario=cenario['user'], imobiliaria=nova,
                                            pode_editar=True).exists()

    def test_ferramentas_de_teste_so_superusuario_fora_do_debug(self, client, cenario, settings):
        settings.DEBUG = False
        _logar(client, cenario, editar=True, excluir=True)
        for nome in ('api_simular_remessa_teste', 'api_simular_retorno_teste', 'api_gerar_logos_teste'):
            assert client.post(reverse(f'core:{nome}')).status_code == 403, nome
