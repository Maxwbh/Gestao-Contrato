"""
Revisão de acesso — grupos A e B.

A1/A2  boletos em lote e remessa CNAB: parcelas e conta de imobiliárias em que
       o usuário pode editar; nada de misturar imobiliárias.
A3/A4  templates de mensagem: escopo por imobiliária, global só do
       superusuário, duplicar por POST, prévia e grade sem HTML injetado.
A5     contabilidades: lista no escopo; criar/excluir só o superusuário;
       editar/configurar só o administrador com acesso a ela.
A6     telas de IA: só o superusuário (D30).
B      listas, painéis e contadores do financeiro só no escopo do usuário.

Dados fictícios.
"""
import json

import pytest
from django.urls import reverse

from core.models import AcessoUsuario, PerfilUsuario

pytestmark = pytest.mark.django_db


@pytest.fixture
def cenario(django_user_model):
    from tests.fixtures.factories import (
        ImobiliariaFactory, ContaBancariaFactory, ImovelFactory, ContratoFactory)
    minha = ImobiliariaFactory(nome='Imobiliária Minha Fictícia')
    outra = ImobiliariaFactory(nome='Imobiliária Outra Fictícia')
    conta_minha = ContaBancariaFactory(imobiliaria=minha)
    conta_outra = ContaBancariaFactory(imobiliaria=outra)
    c_minha = ContratoFactory(imovel=ImovelFactory(imobiliaria=minha), numero_contrato='CTR-MINHA-0001')
    c_outra = ContratoFactory(imovel=ImovelFactory(imobiliaria=outra), numero_contrato='CTR-OUTRA-0001')
    u = django_user_model.objects.create_user(username='usuario-ficticio', password='x')
    acesso = AcessoUsuario.objects.create(usuario=u, contabilidade=minha.contabilidade, imobiliaria=minha,
                                          pode_editar=True, pode_excluir=False, ativo=True)
    return {
        'user': u, 'acesso': acesso, 'minha': minha, 'outra': outra,
        'conta_minha': conta_minha, 'conta_outra': conta_outra,
        'c_minha': c_minha, 'c_outra': c_outra,
        'p_minha': c_minha.parcelas.order_by('numero_parcela').first(),
        'p_outra': c_outra.parcelas.order_by('numero_parcela').first(),
    }


def _logar(client, c, editar=True, excluir=False):
    c['acesso'].pode_editar = editar
    c['acesso'].pode_excluir = excluir
    c['acesso'].save()
    client.force_login(c['user'])
    return client


def _post_json(client, rota, **dados):
    return client.post(reverse(rota), json.dumps(dados), content_type='application/json')


# =============================================================================
# A1 — boletos em lote
# =============================================================================

class TestBoletosLote:
    rota = 'financeiro:api_boletos_lote'

    def test_parcela_de_outra_imobiliaria_403(self, client, cenario):
        _logar(client, cenario)
        r = _post_json(client, self.rota, parcela_ids=[cenario['p_minha'].pk, cenario['p_outra'].pk])
        assert r.status_code == 403
        cenario['p_outra'].refresh_from_db()
        assert not cenario['p_outra'].nosso_numero

    def test_somente_leitura_403(self, client, cenario):
        _logar(client, cenario, editar=False)
        r = _post_json(client, self.rota, parcela_ids=[cenario['p_minha'].pk])
        assert r.status_code == 403

    def test_conta_de_outra_imobiliaria_403(self, client, cenario):
        _logar(client, cenario)
        r = _post_json(client, self.rota, parcela_ids=[cenario['p_minha'].pk],
                       conta_bancaria_id=cenario['conta_outra'].pk)
        assert r.status_code == 403

    def test_conta_de_imobiliaria_diferente_das_parcelas_400(self, client, cenario):
        AcessoUsuario.objects.create(usuario=cenario['user'], contabilidade=cenario['outra'].contabilidade,
                                     imobiliaria=cenario['outra'], pode_editar=True, ativo=True)
        _logar(client, cenario)
        r = _post_json(client, self.rota, parcela_ids=[cenario['p_minha'].pk],
                       conta_bancaria_id=cenario['conta_outra'].pk)
        assert r.status_code == 400


# =============================================================================
# A2 — remessa CNAB
# =============================================================================

class TestRemessa:
    def test_api_gerar_com_conta_de_outra_403(self, client, cenario):
        _logar(client, cenario)
        r = _post_json(client, 'financeiro:api_cnab_remessa_gerar',
                       conta_bancaria_id=cenario['conta_outra'].pk, parcela_ids=[cenario['p_outra'].pk])
        assert r.status_code == 403

    def test_api_gerar_com_parcela_de_outra_403(self, client, cenario):
        _logar(client, cenario)
        r = _post_json(client, 'financeiro:api_cnab_remessa_gerar',
                       conta_bancaria_id=cenario['conta_minha'].pk, parcela_ids=[cenario['p_outra'].pk])
        assert r.status_code == 403

    def test_api_gerar_somente_leitura_403(self, client, cenario):
        _logar(client, cenario, editar=False)
        r = _post_json(client, 'financeiro:api_cnab_remessa_gerar',
                       conta_bancaria_id=cenario['conta_minha'].pk, parcela_ids=[cenario['p_minha'].pk])
        assert r.status_code == 403

    def test_api_gerar_misturando_imobiliarias_400(self, client, cenario):
        AcessoUsuario.objects.create(usuario=cenario['user'], contabilidade=cenario['outra'].contabilidade,
                                     imobiliaria=cenario['outra'], pode_editar=True, ativo=True)
        _logar(client, cenario)
        r = _post_json(client, 'financeiro:api_cnab_remessa_gerar',
                       conta_bancaria_id=cenario['conta_minha'].pk,
                       parcela_ids=[cenario['p_minha'].pk, cenario['p_outra'].pk])
        assert r.status_code == 400

    def test_tela_gerar_post_com_parcela_de_outra_nao_gera(self, client, cenario):
        from financeiro.models import ArquivoRemessa
        _logar(client, cenario)
        r = client.post(reverse('financeiro:gerar_remessa'), {'parcelas': [cenario['p_outra'].pk]})
        assert r.status_code == 302
        assert ArquivoRemessa.objects.count() == 0

    def test_tela_gerar_get_so_mostra_o_escopo(self, client, cenario):
        _logar(client, cenario)
        r = client.get(reverse('financeiro:gerar_remessa'))
        assert r.status_code == 200
        assert list(r.context['imobiliarias']) == [cenario['minha']]
        assert set(r.context['contas_bancarias']) == {cenario['conta_minha']}
        assert cenario['c_outra'] not in list(r.context['contratos'])


# =============================================================================
# A3/A4 — templates de mensagem
# =============================================================================

@pytest.fixture
def templates(cenario):
    from notificacoes.models import TemplateNotificacao, TipoTemplate
    def _novo(nome, imob):
        return TemplateNotificacao.objects.create(nome=nome, codigo=TipoTemplate.CUSTOM,
                                                  imobiliaria=imob, corpo='Corpo fictício')
    return {
        'global': _novo('Template Global Fictício', None),
        'minha': _novo('Template Minha Fictício', cenario['minha']),
        'outra': _novo('Template Outra Fictício', cenario['outra']),
    }


class TestTemplates:
    def test_lista_mostra_global_e_os_da_imobiliaria(self, client, cenario, templates):
        _logar(client, cenario)
        html = client.get(reverse('notificacoes:listar_templates')).content.decode()
        assert 'Template Global Fictício' in html
        assert 'Template Minha Fictício' in html
        assert 'Template Outra Fictício' not in html

    def test_editar_template_de_outra_e_global_403(self, client, cenario, templates):
        _logar(client, cenario, excluir=True)
        for chave in ('outra', 'global'):
            url = reverse('notificacoes:editar_template', args=[templates[chave].pk])
            assert client.get(url).status_code == 403
            assert client.post(url, {'nome': 'Invadido'}).status_code == 403
            url = reverse('notificacoes:excluir_template', args=[templates[chave].pk])
            assert client.post(url).status_code == 403
        templates['global'].refresh_from_db()
        assert templates['global'].nome == 'Template Global Fictício'

    def test_editar_o_proprio_com_pode_editar(self, client, cenario, templates):
        _logar(client, cenario)
        url = reverse('notificacoes:editar_template', args=[templates['minha'].pk])
        assert client.get(url).status_code == 200

    def test_excluir_o_proprio_exige_pode_excluir(self, client, cenario, templates):
        _logar(client, cenario, excluir=False)
        url = reverse('notificacoes:excluir_template', args=[templates['minha'].pk])
        assert client.post(url).status_code == 403
        _logar(client, cenario, excluir=True)
        assert client.post(url).status_code == 302

    def test_criar_somente_leitura_403(self, client, cenario):
        _logar(client, cenario, editar=False)
        assert client.get(reverse('notificacoes:criar_template')).status_code == 403

    def test_criar_nao_aceita_global_nem_outra_imobiliaria(self, client, cenario):
        from notificacoes.models import TemplateNotificacao, TipoTemplate
        _logar(client, cenario)
        r = client.get(reverse('notificacoes:criar_template'))
        assert list(r.context['form'].fields['imobiliaria'].queryset) == [cenario['minha']]
        base = {'nome': 'Novo Fictício', 'codigo': TipoTemplate.CUSTOM, 'corpo': 'Corpo', 'ativo': True}
        client.post(reverse('notificacoes:criar_template'), base)
        client.post(reverse('notificacoes:criar_template'), {**base, 'imobiliaria': cenario['outra'].pk})
        assert not TemplateNotificacao.objects.filter(nome='Novo Fictício').exists()
        client.post(reverse('notificacoes:criar_template'), {**base, 'imobiliaria': cenario['minha'].pk})
        assert TemplateNotificacao.objects.get(nome='Novo Fictício').imobiliaria == cenario['minha']

    def test_duplicar_exige_post_e_escopo(self, client, cenario, templates):
        from notificacoes.models import TemplateNotificacao
        _logar(client, cenario)
        assert client.get(reverse('notificacoes:duplicar_template', args=[templates['minha'].pk])).status_code == 405
        assert client.post(reverse('notificacoes:duplicar_template', args=[templates['outra'].pk])).status_code == 404
        assert TemplateNotificacao.objects.count() == 3
        # A imobiliária do usuário já tem template desse tipo: não duplica (nem dá erro 500).
        r = client.post(reverse('notificacoes:duplicar_template', args=[templates['global'].pk]))
        assert r.status_code == 302
        assert TemplateNotificacao.objects.count() == 3
        # Sem conflito, a cópia de um global vai para a imobiliária do usuário, nunca para a área global.
        templates['minha'].delete()
        client.post(reverse('notificacoes:duplicar_template', args=[templates['global'].pk]))
        copia = TemplateNotificacao.objects.get(nome='Template Global Fictício (Copia)')
        assert copia.imobiliaria == cenario['minha']
        assert copia.ativo is False

    def test_previa_de_outra_404(self, client, cenario, templates):
        _logar(client, cenario)
        assert client.get(reverse('notificacoes:preview_template', args=[templates['outra'].pk])).status_code == 404
        assert client.get(reverse('notificacoes:preview_template', args=[templates['global'].pk])).status_code == 200

    def test_lista_escapa_texto_e_isola_html_do_email(self, client, cenario, templates):
        _logar(client, cenario)
        html = client.get(reverse('notificacoes:listar_templates')).content.decode()
        assert 'function esc(valor)' in html
        assert '${esc(data.nome)}' in html
        assert 'sandbox=""' in html
        assert '${data.corpo_html}' not in html
        assert '${p.value}' not in html


# =============================================================================
# A5 — contabilidades
# =============================================================================

class TestContabilidades:
    def test_lista_so_as_do_usuario(self, client, cenario):
        cenario['minha'].contabilidade.nome = 'Contabilidade Minha Fictícia'
        cenario['minha'].contabilidade.save()
        cenario['outra'].contabilidade.nome = 'Contabilidade Outra Fictícia'
        cenario['outra'].contabilidade.save()
        _logar(client, cenario)
        html = client.get(reverse('core:listar_contabilidades')).content.decode()
        assert 'Contabilidade Minha Fictícia' in html
        assert 'Contabilidade Outra Fictícia' not in html
        assert reverse('core:criar_contabilidade') not in html

    def test_criar_so_superusuario(self, client, cenario):
        _logar(client, cenario, excluir=True)
        assert client.get(reverse('core:criar_contabilidade')).status_code == 403

    def test_editar_e_configurar_outra_403(self, client, cenario):
        PerfilUsuario.objects.update_or_create(usuario=cenario['user'], defaults={'papel': PerfilUsuario.PAPEL_ADMIN})
        _logar(client, cenario)
        pk = cenario['outra'].contabilidade.pk
        assert client.get(reverse('core:editar_contabilidade', args=[pk])).status_code == 403
        assert client.get(reverse('core:contabilidade_configuracoes', args=[pk])).status_code == 403
        assert client.post(reverse('core:contabilidade_configuracoes', args=[pk]), {'nome': 'X'}).status_code == 403

    def test_editar_a_propria_exige_administrador(self, client, cenario):
        _logar(client, cenario)
        pk = cenario['minha'].contabilidade.pk
        assert client.get(reverse('core:editar_contabilidade', args=[pk])).status_code == 403
        PerfilUsuario.objects.update_or_create(usuario=cenario['user'], defaults={'papel': PerfilUsuario.PAPEL_ADMIN})
        assert client.get(reverse('core:editar_contabilidade', args=[pk])).status_code == 200
        assert client.get(reverse('core:contabilidade_configuracoes', args=[pk])).status_code == 200


# =============================================================================
# A6 — IA
# =============================================================================

def test_workflow_ia_so_superusuario(client, cenario):
    _logar(client, cenario, excluir=True)
    assert client.get(reverse('core:ia_workflow_list')).status_code == 403
    assert client.post(reverse('core:ia_workflow_novo'), {'nome': 'X'}).status_code == 403


# =============================================================================
# B — leitura e contadores no escopo do usuário
# =============================================================================

class TestLeituraNoEscopo:
    def _get(self, client, rota, **params):
        r = client.get(reverse(rota), params)
        assert r.status_code == 200
        return r.content.decode()

    def test_api_contratos(self, client, cenario):
        _logar(client, cenario)
        html = self._get(client, 'financeiro:api_contratos')
        assert 'CTR-MINHA-0001' in html and 'CTR-OUTRA-0001' not in html
        html = self._get(client, 'financeiro:api_contratos', imobiliaria=cenario['outra'].pk)
        assert 'CTR-OUTRA-0001' not in html

    def test_api_parcelas_e_vencimentos(self, client, cenario):
        _logar(client, cenario)
        for rota in ('financeiro:api_parcelas', 'financeiro:api_contabilidade_vencimentos'):
            html = self._get(client, rota, imobiliaria=cenario['outra'].pk)
            assert 'CTR-OUTRA-0001' not in html
            assert 'CTR-MINHA-0001' in self._get(client, rota)

    def test_api_relatorio_vencimentos(self, client, cenario):
        _logar(client, cenario)
        dados = json.loads(self._get(client, 'financeiro:api_contabilidade_relatorios_vencimentos',
                                     imobiliaria=cenario['outra'].pk))
        assert 'Imobiliária Outra Fictícia' not in json.dumps(dados, ensure_ascii=False)
        total = sum(g.get('quantidade', 0) or 0 for g in dados.get('grupos', []))
        assert total == 0

    def test_api_imobiliarias(self, client, cenario):
        _logar(client, cenario)
        dados = json.loads(self._get(client, 'financeiro:api_imobiliarias'))
        assert [i['id'] for i in dados['imobiliarias']] == [cenario['minha'].pk]
        dados = json.loads(self._get(client, 'financeiro:api_imobiliarias',
                                     contabilidade=cenario['outra'].contabilidade.pk))
        assert dados['imobiliarias'] == []

    def test_dashboards_de_contabilidade(self, client, cenario):
        _logar(client, cenario)
        r = client.get(reverse('financeiro:dashboard_contabilidade'),
                       {'contabilidade': cenario['outra'].contabilidade.pk})
        assert r.status_code == 200
        assert r.context['contabilidade_selecionada'] is None
        assert list(r.context['contabilidades']) == [cenario['minha'].contabilidade]
        imobs = [s['imobiliaria'] for s in r.context['stats_por_imobiliaria']]
        assert imobs == [cenario['minha']]
        html = self._get(client, 'financeiro:api_dashboard_contabilidade',
                         contabilidade=cenario['outra'].contabilidade.pk)
        assert 'Imobiliária Outra Fictícia' not in html

    def test_cnab_boletos_remessas_e_contadores(self, client, cenario):
        from financeiro.models import Parcela, StatusBoleto
        from tests.fixtures.factories import ArquivoRemessaFactory
        Parcela.objects.filter(pk=cenario['p_outra'].pk).update(
            status_boleto=StatusBoleto.GERADO, conta_bancaria=cenario['conta_outra'], nosso_numero='999')
        ArquivoRemessaFactory(conta_bancaria=cenario['conta_outra'], nome_arquivo='REM-OUTRA.rem')
        _logar(client, cenario)
        assert 'CTR-OUTRA-0001' not in self._get(client, 'financeiro:api_cnab_boletos_disponiveis')
        assert 'CTR-OUTRA-0001' not in self._get(client, 'financeiro:api_cnab_boletos_disponiveis',
                                                 imobiliaria_id=cenario['outra'].pk)
        assert client.get(reverse('financeiro:api_cnab_boletos_disponiveis'),
                          {'conta_bancaria_id': cenario['conta_outra'].pk}).status_code == 404
        assert 'REM-OUTRA' not in self._get(client, 'financeiro:api_cnab_remessas')
        assert json.loads(self._get(client, 'financeiro:api_cnab_boletos_pendentes_count'))['count'] == 0
        assert json.loads(self._get(client, 'financeiro:api_sidebar_pendencias'))['boletos_sem_remessa'] == 0
        r = _post_json(client, 'financeiro:api_boletos_revalidar')
        assert 'CTR-OUTRA-0001' not in r.content.decode()

    def test_superusuario_continua_vendo_tudo(self, client, cenario, django_user_model):
        admin = django_user_model.objects.create_superuser(username='admin-ficticio-ab', password='x')
        client.force_login(admin)
        html = self._get(client, 'financeiro:api_contratos')
        assert 'CTR-MINHA-0001' in html and 'CTR-OUTRA-0001' in html
