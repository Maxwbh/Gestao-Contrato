"""
Revisão de acesso — grupo C: gravação dentro da própria imobiliária.

Ver continua exigindo só o acesso ativo; alterar exige `pode_editar` e excluir
exige `pode_excluir` (AcessoUsuario). O superusuário segue sem restrição (D30).

C1  rotas com id (contrato, parcela, reajuste, remessa…): regra central no
    IsolamentoAcessoMiddleware; POSTs que só calculam continuam abertos.
C2  financeiro sem id: lotes de boletos, reajuste em lote, painéis de remessa,
    boletos e retorno, OFX e carnê (reimprimir é leitura; emitir não).
C3  cadastros: contrato (tela e assistente), imóvel, comprador e importação
    por PDF só em imobiliária editável.

Dados fictícios.
"""
import io
import json

import pytest
from django.urls import reverse

from core.hashids_utils import encode_id
from core.models import AcessoUsuario, Comprador

pytestmark = pytest.mark.django_db


@pytest.fixture
def cenario(django_user_model):
    from tests.fixtures.factories import (
        ImobiliariaFactory, ContaBancariaFactory, ImovelFactory, ContratoFactory)
    minha = ImobiliariaFactory(nome='Imobiliária Minha Fictícia')
    conta = ContaBancariaFactory(imobiliaria=minha)
    imovel_livre = ImovelFactory(imobiliaria=minha, identificacao='Lote Fictício 99')
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=minha), numero_contrato='CTR-C-0001')
    u = django_user_model.objects.create_user(username='usuario-ficticio-c', password='x')
    acesso = AcessoUsuario.objects.create(usuario=u, contabilidade=minha.contabilidade, imobiliaria=minha,
                                          pode_editar=False, pode_excluir=False, ativo=True)
    return {
        'user': u, 'acesso': acesso, 'minha': minha, 'conta': conta,
        'contrato': contrato, 'imovel_livre': imovel_livre,
        'parcela': contrato.parcelas.order_by('numero_parcela').first(),
        'comprador': contrato.comprador,
    }


def _logar(client, c, editar=False, excluir=False):
    c['acesso'].pode_editar = editar
    c['acesso'].pode_excluir = excluir
    c['acesso'].save()
    client.force_login(c['user'])
    return client


def _post_json(client, url, **dados):
    return client.post(url, json.dumps(dados), content_type='application/json')


# =============================================================================
# C1 — regra central (middleware) nas rotas com id
# =============================================================================

class TestMiddlewareEscrita:
    def test_somente_leitura_ve_o_contrato(self, client, cenario):
        _logar(client, cenario)
        r = client.get(reverse('contratos:detalhe', kwargs={'hid': encode_id(cenario['contrato'].pk)}))
        assert r.status_code == 200

    def test_somente_leitura_nao_registra_pagamento(self, client, cenario):
        _logar(client, cenario)
        p = cenario['parcela']
        r = client.post(reverse('financeiro:pagar_parcela_ajax', kwargs={'hid': encode_id(p.pk)}),
                        {'valor_pago': str(p.valor_atual), 'data_pagamento': '2026-01-10'})
        assert r.status_code == 403
        assert r.json()['sucesso'] is False
        p.refresh_from_db()
        assert not p.pago

    def test_somente_leitura_formulario_html_403(self, client, cenario):
        _logar(client, cenario)
        p = cenario['parcela']
        r = client.post(reverse('financeiro:registrar_pagamento', kwargs={'hid': encode_id(p.pk)}),
                        {'valor_pago': str(p.valor_atual), 'data_pagamento': '2026-01-10'})
        assert r.status_code == 403
        p.refresh_from_db()
        assert not p.pago

    def test_editar_sem_excluir_nao_exclui_contrato(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=False)
        r = client.post(reverse('contratos:excluir', kwargs={'hid': encode_id(cenario['contrato'].pk)}))
        assert r.status_code == 403
        assert type(cenario['contrato']).objects.filter(pk=cenario['contrato'].pk).exists()

    def test_com_pode_excluir_passa_pelo_middleware(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        r = client.post(reverse('contratos:excluir', kwargs={'hid': encode_id(cenario['contrato'].pk)}))
        assert r.status_code != 403

    def test_simulacao_de_rescisao_continua_aberta(self, client, cenario):
        _logar(client, cenario)
        r = client.post(reverse('contratos:calcular_rescisao', kwargs={'hid': encode_id(cenario['contrato'].pk)}),
                        {'data_rescisao': '2026-06-01'})
        assert r.status_code == 200

    def test_simulador_antecipacao_previa_aberta_aplicar_bloqueado(self, client, cenario):
        _logar(client, cenario)
        url = reverse('financeiro:simulador_antecipacao', kwargs={'contrato_id': cenario['contrato'].pk})
        previa = client.post(url, {'action': 'preview', 'parcelas': [cenario['parcela'].pk], 'desconto': '1'})
        assert previa.status_code != 403
        aplicar = client.post(url, {'action': 'aplicar', 'parcelas': [cenario['parcela'].pk], 'desconto': '1'})
        assert aplicar.status_code == 403
        cenario['parcela'].refresh_from_db()
        assert not cenario['parcela'].pago

    def test_superusuario_sem_restricao(self, client, cenario, django_user_model):
        admin = django_user_model.objects.create_superuser(username='admin-ficticio-c', password='x')
        client.force_login(admin)
        r = client.post(reverse('contratos:calcular_rescisao', kwargs={'hid': encode_id(cenario['contrato'].pk)}),
                        {'data_rescisao': '2026-06-01'})
        assert r.status_code == 200
        r = client.post(reverse('contratos:excluir', kwargs={'hid': encode_id(cenario['contrato'].pk)}))
        assert r.status_code != 403


# =============================================================================
# C2 — financeiro sem id na rota
# =============================================================================

class TestFinanceiroLote:
    def test_gerar_boletos_de_parcelas(self, client, cenario):
        _logar(client, cenario)
        r = _post_json(client, reverse('financeiro:api_gerar_boletos_parcelas'),
                       parcela_ids=[cenario['parcela'].pk])
        assert r.status_code == 403

    def test_gerar_boletos_em_lote(self, client, cenario):
        _logar(client, cenario)
        r = _post_json(client, reverse('financeiro:api_gerar_boletos_lote'),
                       contratos=[cenario['contrato'].pk])
        assert r.status_code == 403

    def test_reajuste_segue_a_regra_da_hu06(self, client, cenario):
        """HU-06 (decisão do responsável): aplicar reajuste exige só o acesso ativo."""
        _logar(client, cenario)
        r = _post_json(client, reverse('financeiro:aplicar_reajuste_lote'),
                       contrato_ids=[cenario['contrato'].pk])
        assert r.status_code == 200
        r = client.post(reverse('financeiro:aplicar_reajuste_api', kwargs={'contrato_id': cenario['contrato'].pk}),
                        json.dumps({}), content_type='application/json')
        assert r.status_code != 403

    def test_painel_de_boletos_por_imobiliaria_e_por_parcela(self, client, cenario):
        _logar(client, cenario)
        url = reverse('financeiro:boletos_painel_gerar')
        r = _post_json(client, url, escopo='imobiliaria', imobiliaria_id=cenario['minha'].pk)
        assert r.status_code == 403
        r = _post_json(client, url, escopo='parcela', parcela_id=cenario['parcela'].pk)
        assert r.status_code == 403

    def test_painel_de_boletos_com_pode_editar_nao_e_barrado(self, client, cenario):
        _logar(client, cenario, editar=True)
        r = _post_json(client, reverse('financeiro:boletos_painel_gerar'),
                       escopo='imobiliaria', imobiliaria_id=cenario['minha'].pk, modo='previa')
        assert r.status_code == 200

    def test_retorno_pelo_painel(self, client, cenario):
        _logar(client, cenario)
        arquivo = io.BytesIO(b'0' * 240)
        arquivo.name = 'retorno-ficticio.ret'
        r = client.post(reverse('financeiro:remessa_retorno_upload'),
                        {'conta_bancaria_id': cenario['conta'].pk, 'arquivo': arquivo})
        assert r.status_code == 403
        assert not cenario['conta'].arquivos_retorno.exists()

    def test_tela_de_upload_de_retorno_sem_contas(self, client, cenario):
        _logar(client, cenario)
        r = client.get(reverse('financeiro:upload_retorno'))
        assert r.status_code == 200
        assert list(r.context['contas_bancarias']) == []

    def test_ofx_conciliar_bloqueado_simulacao_aberta(self, client, cenario):
        _logar(client, cenario)
        url = reverse('financeiro:upload_ofx')

        def enviar(**extra):
            arq = io.BytesIO(b'OFXHEADER:100\n')
            arq.name = 'extrato-ficticio.ofx'
            return client.post(url, {'arquivo_ofx': arq, 'imobiliaria_id': cenario['minha'].pk, **extra})

        assert enviar().status_code == 403
        assert enviar(dry_run='1').status_code != 403

    def test_carne_que_emitiria_boleto(self, client, cenario):
        _logar(client, cenario)
        r = _post_json(client, reverse('financeiro:download_carne_multiplos'),
                       contratos=[{'contrato_id': cenario['contrato'].pk,
                                   'parcela_ids': [cenario['parcela'].pk]}])
        assert r.status_code == 403

    def test_carne_de_um_contrato_que_emitiria_boleto(self, client, cenario):
        _logar(client, cenario)
        r = _post_json(client, reverse('financeiro:download_carne_pdf',
                                       kwargs={'contrato_id': cenario['contrato'].pk}),
                       parcela_ids=[cenario['parcela'].pk])
        assert r.status_code == 403


# =============================================================================
# C3 — cadastros
# =============================================================================

class TestCadastros:
    def test_novo_contrato_e_assistente_redirecionam(self, client, cenario):
        _logar(client, cenario)
        for url in (reverse('contratos:criar'), reverse('contratos:wizard')):
            r = client.get(url)
            assert r.status_code == 302
            assert r.url == reverse('contratos:listar')

    def test_importacao_por_pdf_redireciona(self, client, cenario):
        _logar(client, cenario)
        r = client.get(reverse('contratos:upload_importacao'))
        assert r.status_code == 302

    def test_formulario_de_contrato_so_oferece_imobiliaria_editavel(self, cenario):
        from tests.fixtures.factories import ImobiliariaFactory
        from contratos.forms import ContratoForm, ContratoWizardBasicoForm
        editavel = ImobiliariaFactory(nome='Imobiliária Editável Fictícia')
        AcessoUsuario.objects.create(usuario=cenario['user'], contabilidade=editavel.contabilidade,
                                     imobiliaria=editavel, pode_editar=True, ativo=True)
        for form_cls in (ContratoForm, ContratoWizardBasicoForm):
            ids = set(form_cls(user=cenario['user']).fields['imobiliaria'].queryset.values_list('pk', flat=True))
            assert ids == {editavel.pk}

    def test_novo_imovel_redireciona(self, client, cenario):
        _logar(client, cenario)
        r = client.get(reverse('core:criar_imovel'))
        assert r.status_code == 302

    def test_editar_imovel_somente_leitura(self, client, cenario):
        _logar(client, cenario)
        im = cenario['imovel_livre']
        r = client.post(reverse('core:editar_imovel', kwargs={'pk': im.pk}),
                        {'identificacao': 'Alterado', 'imobiliaria': cenario['minha'].pk})
        assert r.status_code == 302
        im.refresh_from_db()
        assert im.identificacao == 'Lote Fictício 99'

    def test_lista_de_imoveis_sem_acoes_de_escrita(self, client, cenario):
        _logar(client, cenario)
        im = cenario['imovel_livre']
        html = client.get(reverse('core:listar_imoveis')).content.decode()
        assert reverse('core:editar_imovel', kwargs={'pk': im.pk}) not in html
        assert reverse('core:excluir_imovel', kwargs={'pk': im.pk}) not in html
        assert reverse('core:criar_imovel') not in html
        _logar(client, cenario, editar=True)
        html = client.get(reverse('core:listar_imoveis')).content.decode()
        assert reverse('core:editar_imovel', kwargs={'pk': im.pk}) in html
        assert reverse('core:excluir_imovel', kwargs={'pk': im.pk}) not in html

    def test_botoes_de_cadastro_escondidos(self, client, cenario):
        _logar(client, cenario)
        html = client.get(reverse('contratos:listar')).content.decode()
        assert reverse('contratos:upload_importacao') not in html
        assert reverse('contratos:criar') not in html
        _logar(client, cenario, editar=True)
        html = client.get(reverse('contratos:listar')).content.decode()
        assert reverse('contratos:criar') in html

    def test_excluir_imovel_sem_pode_excluir(self, client, cenario):
        _logar(client, cenario, editar=True)
        im = cenario['imovel_livre']
        client.post(reverse('core:excluir_imovel', kwargs={'pk': im.pk}))
        im.refresh_from_db()
        assert im.ativo

    def test_excluir_imovel_com_pode_excluir(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        im = cenario['imovel_livre']
        client.post(reverse('core:excluir_imovel', kwargs={'pk': im.pk}))
        im.refresh_from_db()
        assert not im.ativo

    def test_novo_comprador_redireciona(self, client, cenario):
        _logar(client, cenario)
        r = client.get(reverse('core:criar_comprador'))
        assert r.status_code == 302

    def test_comprador_rapido_do_assistente_recusado(self, client, cenario):
        _logar(client, cenario)
        antes = Comprador.objects.count()
        r = client.post(reverse('contratos:wizard_comprador_rapido'),
                        {'tipo_pessoa': 'PF', 'nome': 'Pessoa Fictícia Nova', 'cpf': '529.982.247-25'})
        assert r.status_code in (302, 400, 403)
        assert Comprador.objects.count() == antes

    def test_editar_comprador_somente_leitura(self, client, cenario):
        _logar(client, cenario)
        comp = cenario['comprador']
        nome = comp.nome
        r = client.post(reverse('core:editar_comprador', kwargs={'pk': comp.pk}),
                        {'nome': 'Nome Alterado Fictício', 'tipo_pessoa': comp.tipo_pessoa})
        assert r.status_code == 302
        comp.refresh_from_db()
        assert comp.nome == nome

    def test_api_comprador_atualizar_e_excluir(self, client, cenario):
        comp = cenario['comprador']
        _logar(client, cenario)
        r = client.patch(reverse('core:api_comprador_atualizar', kwargs={'pk': comp.pk}),
                         json.dumps({'nome': 'X'}), content_type='application/json')
        assert r.status_code == 403
        _logar(client, cenario, editar=True)
        r = client.patch(reverse('core:api_comprador_atualizar', kwargs={'pk': comp.pk}),
                         json.dumps({'ativo': False}), content_type='application/json')
        assert r.status_code == 403
        r = client.delete(reverse('core:api_comprador_excluir', kwargs={'pk': comp.pk}))
        assert r.status_code == 403
        comp.refresh_from_db()
        assert comp.ativo

    def test_api_criar_comprador_somente_leitura(self, client, cenario):
        _logar(client, cenario)
        antes = Comprador.objects.count()
        r = _post_json(client, reverse('core:api_compradores'),
                       tipo_pessoa='PF', nome='Pessoa Fictícia API', cpf='529.982.247-25')
        assert r.status_code == 400
        assert Comprador.objects.count() == antes

    def test_importacao_cria_imobiliaria_e_da_acesso(self, cenario):
        """Imobiliária nova criada na importação ganha acesso de edição para quem importou."""
        from contratos.models import ContratoImportacao
        from contratos.services.importacao_ia import confirmar_importacao
        cenario['acesso'].pode_editar = True
        cenario['acesso'].save()
        imp = ContratoImportacao.objects.create(arquivo_nome='ficticio.pdf', criado_por=cenario['user'])
        post = {
            'imob_tipo_pessoa': 'PJ', 'imob_nome': 'Vendedor Fictício', 'imob_cnpj': '11222333000181',
            'comprador_match_id': str(cenario['comprador'].pk),
            'imov_identificacao': 'Lote Fictício 7', 'imov_tipo': 'LOTE',
            'numero_contrato': 'CTR-IMP-0001', 'data_contrato': '2026-01-05',
            'valor_total': '100000', 'valor_entrada': '10000', 'numero_parcelas': '12',
            'dia_vencimento': '10', 'data_primeiro_vencimento': '2026-02-10',
        }
        contrato = confirmar_importacao(imp, post, cenario['user'])
        assert AcessoUsuario.objects.filter(
            usuario=cenario['user'], imobiliaria=contrato.imobiliaria, pode_editar=True).exists()
