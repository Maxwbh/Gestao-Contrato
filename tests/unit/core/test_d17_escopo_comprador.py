"""
D17 — Escopo de visualização do comprador.

Vínculo cadastral direto comprador ↔ imobiliária (várias possíveis) e helper
único `compradores_visiveis`: o usuário comum vê o comprador vinculado a uma
imobiliária sua OU com contrato numa imobiliária sua; staff/superuser veem
todos. Cobre a tabela da decisão e cada ponto onde a regra é aplicada.
"""
import importlib
import json

import pytest
from django.apps import apps as django_apps
from django.core.cache import cache
from django.urls import reverse

from core.models import (
    Comprador, CompradorImobiliaria, compradores_visiveis,
    usuario_pode_ver_comprador, vincular_comprador_imobiliaria,
)
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    CompradorFactory,
    ContratoFactory,
    ImobiliariaFactory,
    ImovelFactory,
    NotificacaoFactory,
    ParcelaFactory,
    UserFactory,
)


@pytest.fixture
def cenario(db):
    """Usuário comum com acesso só à imobiliária A; B é de outra equipe.

    - com_contrato: contrato em A (sem vínculo cadastral explícito anterior)
    - so_cadastro: vinculado a A, sem contrato
    - de_b: contrato só em B
    - compartilhado: vinculado a A e com contrato em B
    - orfao: sem vínculo e sem contrato
    """
    cache.clear()
    user = UserFactory(is_staff=False, is_superuser=False)
    imob_a = AcessoUsuarioFactory(usuario=user).imobiliaria
    imob_b = ImobiliariaFactory()

    com_contrato = CompradorFactory(nome='Comprador Com Contrato A')
    contrato_a = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_a), comprador=com_contrato)
    CompradorImobiliaria.objects.filter(comprador=com_contrato).delete()  # só pelo contrato

    so_cadastro = CompradorFactory(nome='Comprador So Cadastro A')
    vincular_comprador_imobiliaria(so_cadastro, imob_a)

    de_b = CompradorFactory(nome='Comprador Exclusivo B')
    contrato_b = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_b), comprador=de_b)

    compartilhado = CompradorFactory(nome='Comprador Compartilhado AB')
    vincular_comprador_imobiliaria(compartilhado, imob_a)
    contrato_comp_b = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_b), comprador=compartilhado)

    orfao = CompradorFactory(nome='Comprador Sem Vinculo')

    return {
        'user': user, 'imob_a': imob_a, 'imob_b': imob_b,
        'com_contrato': com_contrato, 'so_cadastro': so_cadastro, 'de_b': de_b,
        'compartilhado': compartilhado, 'orfao': orfao,
        'contrato_a': contrato_a, 'contrato_b': contrato_b, 'contrato_comp_b': contrato_comp_b,
    }


@pytest.fixture
def client_a(client, cenario):
    client.force_login(cenario['user'])
    return client


def _nomes_lista(client):
    resp = client.get(reverse('core:listar_compradores'))
    assert resp.status_code == 200
    return {c.nome for c in resp.context['compradores']}


# =============================================================================
# Tabela da D17
# =============================================================================

@pytest.mark.django_db
class TestTabelaD17:
    def test_com_contrato_da_sua_imobiliaria_visualiza(self, client_a, cenario):
        assert 'Comprador Com Contrato A' in _nomes_lista(client_a)
        assert usuario_pode_ver_comprador(cenario['user'], cenario['com_contrato'])

    def test_sem_contrato_cadastrado_na_sua_imobiliaria_visualiza(self, client_a, cenario):
        assert 'Comprador So Cadastro A' in _nomes_lista(client_a)

    def test_exclusivo_de_outra_imobiliaria_nao_visualiza(self, client_a, cenario):
        assert 'Comprador Exclusivo B' not in _nomes_lista(client_a)
        assert not usuario_pode_ver_comprador(cenario['user'], cenario['de_b'])

    def test_compartilhado_visualiza_cadastro(self, client_a, cenario):
        assert 'Comprador Compartilhado AB' in _nomes_lista(client_a)
        resp = client_a.get(reverse('core:editar_comprador', args=[cenario['compartilhado'].pk]))
        assert resp.status_code == 200

    def test_compartilhado_nao_mostra_historico_da_outra_imobiliaria(self, client_a, cenario):
        comp = cenario['compartilhado']
        contrato_comp_a = ContratoFactory(
            imovel=ImovelFactory(imobiliaria=cenario['imob_a']), comprador=comp,
        )
        notif_a = NotificacaoFactory(parcela=ParcelaFactory(contrato=contrato_comp_a),
                                     destinatario='aviso-a@exemplo.test')
        notif_b = NotificacaoFactory(parcela=ParcelaFactory(contrato=cenario['contrato_comp_b']),
                                     destinatario='aviso-b@exemplo.test')
        resp = client_a.get(reverse('core:editar_comprador', args=[comp.pk]))
        ids = {n.pk for n in resp.context['notificacoes_recentes']}
        assert notif_a.pk in ids
        assert notif_b.pk not in ids
        assert 'aviso-b@exemplo.test' not in resp.content.decode()

    def test_sem_qualquer_vinculo_nao_visualiza(self, client_a, cenario):
        assert 'Comprador Sem Vinculo' not in _nomes_lista(client_a)

    def test_superuser_ve_todos_e_staff_so_o_escopo(self, client, cenario):
        client.force_login(UserFactory(is_superuser=True, is_staff=True))
        assert {'Comprador Exclusivo B', 'Comprador Sem Vinculo',
                'Comprador So Cadastro A'} <= _nomes_lista(client)
        # D30: staff sem acesso não vê comprador de imobiliária nenhuma
        client.force_login(UserFactory(is_staff=True))
        assert not {'Comprador Exclusivo B', 'Comprador Sem Vinculo',
                    'Comprador So Cadastro A'} & _nomes_lista(client)

    def test_total_da_lista_respeita_escopo(self, client_a, cenario):
        resp = client_a.get(reverse('core:listar_compradores'))
        assert resp.context['total_compradores'] == 3

    def test_usuario_sem_imobiliaria_nao_ve_nada(self, client, cenario):
        client.force_login(UserFactory(is_staff=False))
        assert _nomes_lista(client) == set()


# =============================================================================
# Consulta, edição e exclusão (fora do escopo → 404)
# =============================================================================

@pytest.mark.django_db
class TestDetalheEdicaoExclusao:
    def test_editar_fora_do_escopo_404(self, client_a, cenario):
        for c in (cenario['de_b'], cenario['orfao']):
            assert client_a.get(reverse('core:editar_comprador', args=[c.pk])).status_code == 404
            resp = client_a.post(reverse('core:editar_comprador', args=[c.pk]), {'nome': 'X'})
            assert resp.status_code == 404

    def test_excluir_fora_do_escopo_404_e_nao_desativa(self, client_a, cenario):
        de_b = cenario['de_b']
        resp = client_a.post(reverse('core:excluir_comprador', args=[de_b.pk]))
        assert resp.status_code == 404
        de_b.refresh_from_db()
        assert de_b.ativo is True

    def test_excluir_no_escopo_desativa(self, client_a, cenario):
        # Grupo C: desativar exige pode_excluir na imobiliária do comprador.
        from core.models import AcessoUsuario
        AcessoUsuario.objects.filter(usuario=cenario['user']).update(pode_excluir=True)
        alvo = cenario['so_cadastro']
        resp = client_a.post(reverse('core:excluir_comprador', args=[alvo.pk]))
        assert resp.status_code == 302
        alvo.refresh_from_db()
        assert alvo.ativo is False


# =============================================================================
# Cadastro: vínculo automático / escolha limitada
# =============================================================================

def _dados_comprador(cpf='111.222.333-44', nome='Novo Comprador D17', **extra):
    dados = {
        'tipo_pessoa': 'PF', 'nome': nome, 'cpf': cpf,
        'notificar_email': 'on',
    }
    dados.update(extra)
    return dados


@pytest.mark.django_db
class TestCadastroVinculo:
    def test_uma_imobiliaria_vincula_automaticamente(self, client_a, cenario):
        resp = client_a.get(reverse('core:criar_comprador'))
        assert 'imobiliarias_vinculo' not in resp.context['form'].fields
        resp = client_a.post(reverse('core:criar_comprador'), _dados_comprador())
        assert resp.status_code == 302
        novo = Comprador.objects.get(nome='Novo Comprador D17')
        assert list(novo.imobiliarias.all()) == [cenario['imob_a']]
        assert novo.vinculos_imobiliaria.get().origem == CompradorImobiliaria.ORIGEM_CADASTRO
        # não desaparece da lista antes do primeiro contrato
        assert 'Novo Comprador D17' in _nomes_lista(client_a)

    def test_varias_imobiliarias_exige_escolha_limitada_ao_escopo(self, client, cenario):
        user = cenario['user']
        imob_c = AcessoUsuarioFactory(usuario=user, contabilidade=cenario['imob_a'].contabilidade).imobiliaria
        client.force_login(user)
        resp = client.get(reverse('core:criar_comprador'))
        campo = resp.context['form'].fields['imobiliarias_vinculo']
        assert set(campo.queryset) == {cenario['imob_a'], imob_c}
        assert campo.required

        # sem escolha → erro
        resp = client.post(reverse('core:criar_comprador'), _dados_comprador())
        assert resp.status_code == 200
        assert 'imobiliarias_vinculo' in resp.context['form'].errors
        assert not Comprador.objects.filter(nome='Novo Comprador D17').exists()

        # imobiliária fora do escopo → erro de campo
        resp = client.post(reverse('core:criar_comprador'),
                           _dados_comprador(imobiliarias_vinculo=[cenario['imob_b'].pk]))
        assert resp.status_code == 200
        assert 'imobiliarias_vinculo' in resp.context['form'].errors

        # escolha válida
        resp = client.post(reverse('core:criar_comprador'),
                           _dados_comprador(imobiliarias_vinculo=[imob_c.pk]))
        assert resp.status_code == 302
        novo = Comprador.objects.get(nome='Novo Comprador D17')
        assert list(novo.imobiliarias.all()) == [imob_c]

    def test_usuario_sem_imobiliaria_nao_cadastra(self, client, db):
        client.force_login(UserFactory(is_staff=False))
        resp = client.post(reverse('core:criar_comprador'), _dados_comprador(), follow=True)
        # Grupo C: sem imobiliária editável a tela de cadastro nem abre.
        assert resp.redirect_chain and resp.redirect_chain[-1][0] == reverse('core:listar_compradores')
        assert not Comprador.objects.filter(nome='Novo Comprador D17').exists()
        assert 'nenhuma imobiliária' in resp.content.decode()

    def test_superusuario_cadastra_sem_vinculo_opcional(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        resp = client.get(reverse('core:criar_comprador'))
        assert not resp.context['form'].fields['imobiliarias_vinculo'].required
        resp = client.post(reverse('core:criar_comprador'), _dados_comprador())
        assert resp.status_code == 302
        novo = Comprador.objects.get(nome='Novo Comprador D17')
        assert not novo.imobiliarias.exists()
        assert not usuario_pode_ver_comprador(cenario['user'], novo)

    def test_cpf_existente_so_em_outra_imobiliaria_nao_revela_dados(self, client_a, cenario):
        """CPF não é único no modelo: o operador de A cadastra o seu próprio
        registro e nada do cadastro de B aparece para ele."""
        de_b = cenario['de_b']
        resp = client_a.post(reverse('core:criar_comprador'),
                             _dados_comprador(cpf=de_b.cpf, nome='Homonimo Em A'), follow=True)
        assert resp.status_code == 200
        html = resp.content.decode()
        assert de_b.nome not in html
        assert de_b.email not in html
        novo = Comprador.objects.get(nome='Homonimo Em A')
        assert novo.pk != de_b.pk
        assert list(novo.imobiliarias.all()) == [cenario['imob_a']]
        assert not usuario_pode_ver_comprador(cenario['user'], de_b)


# =============================================================================
# Contrato garante o vínculo
# =============================================================================

@pytest.mark.django_db
class TestContratoGaranteVinculo:
    def test_criar_contrato_vincula_comprador_a_imobiliaria_do_contrato(self, cenario):
        comp = cenario['so_cadastro']
        contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=cenario['imob_b']), comprador=comp)
        assert set(comp.imobiliarias.all()) == {cenario['imob_a'], cenario['imob_b']}
        v = CompradorImobiliaria.objects.get(comprador=comp, imobiliaria=contrato.imobiliaria)
        assert v.origem == CompradorImobiliaria.ORIGEM_CONTRATO

    def test_vinculo_idempotente(self, cenario):
        comp = cenario['so_cadastro']
        vincular_comprador_imobiliaria(comp, cenario['imob_a'])
        ContratoFactory(imovel=ImovelFactory(imobiliaria=cenario['imob_a']), comprador=comp)
        assert CompradorImobiliaria.objects.filter(comprador=comp).count() == 1


# =============================================================================
# Migração de dados
# =============================================================================

@pytest.mark.django_db
def test_migracao_preenche_vinculo_pelos_contratos(cenario):
    mig = importlib.import_module('core.migrations.0035_comprador_imobiliaria')
    CompradorImobiliaria.objects.all().delete()
    mig.preencher_vinculos(django_apps, None)
    pares = set(CompradorImobiliaria.objects.values_list('comprador_id', 'imobiliaria_id'))
    assert (cenario['com_contrato'].pk, cenario['imob_a'].pk) in pares
    assert (cenario['de_b'].pk, cenario['imob_b'].pk) in pares
    assert (cenario['compartilhado'].pk, cenario['imob_b'].pk) in pares
    assert not CompradorImobiliaria.objects.filter(comprador=cenario['orfao']).exists()
    assert not CompradorImobiliaria.objects.filter(comprador=cenario['so_cadastro']).exists()
    assert set(CompradorImobiliaria.objects.values_list('origem', flat=True)) == {'MIGRACAO'}
    # rodar de novo não duplica
    mig.preencher_vinculos(django_apps, None)
    assert CompradorImobiliaria.objects.count() == len(pares)


# =============================================================================
# Busca global, painel geral, formulários de contrato, relatórios, APIs
# =============================================================================

@pytest.mark.django_db
class TestPontosDeAplicacao:
    def test_busca_global(self, client_a, cenario):
        data = client_a.get(reverse('core:api_busca_global'), {'q': 'Comprador'}).json()
        nomes = {r['titulo'] for r in data['results'] if r['tipo'] == 'comprador'}
        assert nomes == {'Comprador Com Contrato A', 'Comprador So Cadastro A',
                         'Comprador Compartilhado AB'}

    def test_painel_geral_conta_pelo_helper(self, client_a, cenario):
        resp = client_a.get(reverse('core:dashboard'))
        assert resp.context['total_compradores'] == 3

    def test_form_contrato_simples(self, cenario):
        from contratos.forms import ContratoForm
        form = ContratoForm(user=cenario['user'])
        qs = set(form.fields['comprador'].queryset)
        assert {cenario['com_contrato'], cenario['so_cadastro'], cenario['compartilhado']} == qs
        form = ContratoForm(data={'comprador': cenario['de_b'].pk}, user=cenario['user'])
        assert 'comprador' in form.errors

    def test_form_contrato_edicao_mantem_comprador_atual(self, cenario):
        from contratos.forms import ContratoForm
        form = ContratoForm(instance=cenario['contrato_a'], user=cenario['user'])
        assert cenario['com_contrato'] in set(form.fields['comprador'].queryset)

    def test_form_contrato_wizard(self, client_a, cenario):
        from contratos.forms import ContratoWizardBasicoForm
        form = ContratoWizardBasicoForm(user=cenario['user'])
        qs = set(form.fields['comprador'].queryset)
        assert cenario['so_cadastro'] in qs
        assert cenario['de_b'] not in qs and cenario['orfao'] not in qs
        form = ContratoWizardBasicoForm(data={'comprador': cenario['orfao'].pk}, user=cenario['user'])
        assert 'comprador' in form.errors
        # tela do wizard também não lista o comprador de B
        html = client_a.get(reverse('contratos:wizard', args=['basico'])).content.decode()
        assert 'Comprador Exclusivo B' not in html
        assert 'Comprador So Cadastro A' in html

    def test_filtro_de_compradores_do_relatorio_de_parcelas(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:listar_parcelas'))
        assert resp.status_code == 200
        nomes = {c.nome for c in resp.context['compradores']}
        assert 'Comprador So Cadastro A' in nomes
        assert 'Comprador Exclusivo B' not in nomes
        assert 'Comprador Sem Vinculo' not in nomes

    def test_api_listagem(self, client_a, cenario):
        data = client_a.get(reverse('core:api_compradores'), {'page_size': 100}).json()
        nomes = {c['nome'] for c in data['compradores']}
        assert nomes == {'Comprador Com Contrato A', 'Comprador So Cadastro A',
                         'Comprador Compartilhado AB'}
        assert data['total'] == 3
        data = client_a.get(reverse('core:api_compradores'), {'q': 'Exclusivo'}).json()
        assert data['total'] == 0

    def test_api_detalhe_atualizar_excluir_status_fora_do_escopo_404(self, client_a, cenario):
        pk = cenario['de_b'].pk
        assert client_a.get(reverse('core:api_comprador_detalhe', args=[pk])).status_code == 404
        assert client_a.get(reverse('core:api_comprador_status', args=[pk])).status_code == 404
        resp = client_a.patch(reverse('core:api_comprador_atualizar', args=[pk]),
                              data=json.dumps({'nome': 'Invadido'}), content_type='application/json')
        assert resp.status_code == 404
        resp = client_a.delete(reverse('core:api_comprador_excluir', args=[pk]))
        assert resp.status_code == 404
        cenario['de_b'].refresh_from_db()
        assert cenario['de_b'].nome == 'Comprador Exclusivo B' and cenario['de_b'].ativo

    def test_api_detalhe_no_escopo(self, client_a, cenario):
        pk = cenario['so_cadastro'].pk
        assert client_a.get(reverse('core:api_comprador_detalhe', args=[pk])).status_code == 200
        assert client_a.get(reverse('core:api_comprador_status', args=[pk])).status_code == 200

    def test_api_criar_vincula_unica_imobiliaria(self, client_a, cenario):
        resp = client_a.post(reverse('core:api_compradores'),
                             data=json.dumps({'nome': 'Via API', 'cpf': '999.888.777-66'}),
                             content_type='application/json')
        assert resp.status_code == 201
        novo = Comprador.objects.get(nome='Via API')
        assert list(novo.imobiliarias.all()) == [cenario['imob_a']]

    def test_api_criar_imobiliaria_fora_do_escopo_recusa(self, client_a, cenario):
        resp = client_a.post(reverse('core:api_compradores'),
                             data=json.dumps({'nome': 'Via API', 'cpf': '999.888.777-66',
                                              'imobiliarias': [cenario['imob_b'].pk]}),
                             content_type='application/json')
        assert resp.status_code == 400
        assert not Comprador.objects.filter(nome='Via API').exists()

    def test_api_criar_com_varias_imobiliarias_exige_escolha(self, client, cenario):
        user = cenario['user']
        imob_c = AcessoUsuarioFactory(usuario=user, contabilidade=cenario['imob_a'].contabilidade).imobiliaria
        client.force_login(user)
        url = reverse('core:api_compradores')
        resp = client.post(url, data=json.dumps({'nome': 'Via API', 'cpf': '999.888.777-66'}),
                           content_type='application/json')
        assert resp.status_code == 400
        resp = client.post(url, data=json.dumps({'nome': 'Via API', 'cpf': '999.888.777-66',
                                                 'imobiliarias': [imob_c.pk]}),
                           content_type='application/json')
        assert resp.status_code == 201
        assert list(Comprador.objects.get(nome='Via API').imobiliarias.all()) == [imob_c]

    def test_importacao_ia_nao_casa_comprador_de_outra_imobiliaria(self, cenario):
        from contratos.services.importacao_ia import _match_comprador
        user = cenario['user']
        assert _match_comprador({'cpf': cenario['de_b'].cpf}, user) is None
        assert _match_comprador({'cpf': cenario['so_cadastro'].cpf}, user) == cenario['so_cadastro']

    def test_helper_restringe_queryset_informado(self, cenario):
        qs = Comprador.objects.filter(nome__startswith='Comprador So')
        assert list(compradores_visiveis(cenario['user'], qs)) == [cenario['so_cadastro']]
