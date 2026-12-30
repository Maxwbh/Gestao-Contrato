"""
Importação por PDF — imobiliária do documento x imobiliária do cadastro.

- O CNPJ casa sem depender da pontuação.
- O nome só casa quando não há dúvida e nunca com quem tem outro CNPJ.
- Na revisão a pessoa escolhe a imobiliária; a encontrada vem selecionada.
- O contrato não é criado com imóvel de outra imobiliária, nem com CNPJ já
  cadastrado; a mensagem diz o que fazer.
"""
import pytest
from django.test import Client
from django.urls import reverse

from contratos.services.importacao_ia import ProcessadorImportacao, _match_imobiliaria


@pytest.fixture
def cenario(db):
    from core.models import AcessoUsuario, Imobiliaria
    from tests.fixtures.factories import ContabilidadeFactory, ImobiliariaFactory, UserFactory
    contab = ContabilidadeFactory()
    alfa = ImobiliariaFactory(contabilidade=contab, nome='Imobiliária Alfa Ficticia',
                              cnpj='11.222.333/0001-81')
    beta = ImobiliariaFactory(contabilidade=contab, nome='Imobiliária Beta Ficticia',
                              cnpj='44.555.666/0001-99')
    user = UserFactory()
    for imob in (alfa, beta):
        AcessoUsuario.objects.create(usuario=user, contabilidade=contab, imobiliaria=imob,
                                     ativo=True, pode_editar=True)
    client = Client()
    client.force_login(user)
    return {'user': user, 'client': client, 'alfa': alfa, 'beta': beta, 'contab': contab,
            'qs': Imobiliaria.objects.filter(pk__in=[alfa.pk, beta.pk])}


def _dados(imob):
    return {
        'numero_contrato': 'CTR-FIC-1',
        'imobiliaria': imob,
        'comprador': {'nome': 'Comprador Ficticio', 'tipo_pessoa': 'PF'},
        'imovel': {'identificacao': 'Quadra Z Lote 1', 'matricula': 'MAT-FIC-1', 'tipo': 'LOTE'},
    }


class TestMatch:
    def test_cnpj_sem_pontuacao_casa(self, cenario):
        assert _match_imobiliaria({'cnpj': '44555666000199'}, cenario['qs']) == cenario['beta']

    def test_cnpj_manda_sobre_o_nome(self, cenario):
        # Nome de uma, CNPJ de outra: vale o CNPJ.
        dados = {'cnpj': '44.555.666/0001-99', 'nome': 'Imobiliária Alfa Ficticia'}
        assert _match_imobiliaria(dados, cenario['qs']) == cenario['beta']

    def test_nome_nao_casa_com_quem_tem_outro_cnpj(self, cenario):
        # Antes: o nome casava com a Alfa mesmo com CNPJ diferente no documento.
        dados = {'cnpj': '99.888.777/0001-00', 'nome': 'Imobiliária Alfa Ficticia'}
        assert _match_imobiliaria(dados, cenario['qs']) is None

    def test_nome_ambiguo_nao_escolhe(self, cenario):
        # Antes: "Imobiliária" casava com a primeira que aparecesse.
        assert _match_imobiliaria({'nome': 'Imobiliária'}, cenario['qs']) is None

    def test_nome_exato_sem_documento(self, cenario):
        assert _match_imobiliaria({'nome': 'imobiliária beta ficticia'}, cenario['qs']) == cenario['beta']

    def test_processar_lista_editaveis_e_documento(self, cenario):
        r = ProcessadorImportacao().processar(_dados({'cnpj': '11.222.333/0001-81'}), cenario['user'])
        assert r['imobiliaria_match'] == cenario['alfa']
        assert set(r['imobiliarias_editaveis']) == {cenario['alfa'], cenario['beta']}
        assert r['documento_vendedor'] == '11222333000181'


class TestRevisao:
    def _importacao(self, user, dados):
        from contratos.models import ContratoImportacao
        return ContratoImportacao.objects.create(arquivo_nome='ficticio.pdf', status='REVISAO',
                                                 dados_extraidos=dados, criado_por=user)

    def test_lista_com_encontrada_selecionada(self, cenario):
        imp = self._importacao(cenario['user'], _dados({'nome': 'X', 'cnpj': '44.555.666/0001-99'}))
        html = cenario['client'].get(reverse('contratos:revisao_importacao', kwargs={'pk': imp.pk})).content.decode()
        assert 'id="imobEscolha"' in html
        assert f'value="{cenario["beta"].pk}"' in html
        trecho = html[html.index(f'value="{cenario["beta"].pk}"'):][:300]
        assert 'selected' in trecho
        assert 'Cadastrar nova com os dados do documento' in html

    def test_imovel_de_outra_imobiliaria_mostra_aviso(self, cenario):
        from tests.fixtures.factories import ImovelFactory
        ImovelFactory(imobiliaria=cenario['alfa'], matricula='MAT-FIC-1')
        # Documento sem imobiliária conhecida: o imóvel casa na Alfa.
        imp = self._importacao(cenario['user'], _dados({'nome': 'Vendedor Novo', 'cnpj': '12.345.678/0001-95'}))
        html = cenario['client'].get(reverse('contratos:revisao_importacao', kwargs={'pk': imp.pk})).content.decode()
        assert 'id="imovelDivergente"' in html
        assert f'data-imobiliaria="{cenario["alfa"].pk}"' in html


class TestConfirmar:
    def _post(self, **extra):
        base = {
            'comprador_match_id': '', 'comp_nome': 'Comprador Ficticio', 'comp_tipo_pessoa': 'PF', 'comp_cpf': '529.982.247-25',
            'numero_contrato': 'CTR-FIC-1', 'data_contrato': '2024-03-01',
            'data_primeiro_vencimento': '2024-04-01', 'valor_total': '100000', 'valor_entrada': '0',
            'numero_parcelas': '10', 'dia_vencimento': '1', 'tipo_correcao': 'IPCA',
            'prazo_reajuste_meses': '12', 'percentual_juros_mora': '1.00', 'percentual_multa': '2.00',
            'interm_count': '0', 'imov_tipo': 'LOTE', 'imov_identificacao': 'Quadra Z Lote 1',
        }
        base.update(extra)
        return base

    def _confirmar(self, cenario, post):
        from contratos.models import ContratoImportacao
        imp = ContratoImportacao.objects.create(arquivo_nome='ficticio.pdf', status='REVISAO',
                                                dados_extraidos={}, criado_por=cenario['user'])
        resp = cenario['client'].post(reverse('contratos:confirmar_importacao', kwargs={'pk': imp.pk}),
                                      post, follow=True)
        imp.refresh_from_db()
        return imp, [str(m) for m in resp.context['messages']]

    def test_escolher_outra_imobiliaria_que_a_do_documento(self, cenario):
        imp, _ = self._confirmar(cenario, self._post(imobiliaria_match_id=str(cenario['beta'].pk)))
        assert imp.status == 'CONCLUIDO'
        assert imp.contrato_criado.imobiliaria == cenario['beta']
        assert imp.contrato_criado.imovel.imobiliaria == cenario['beta']

    def test_imovel_de_outra_imobiliaria_recusado_com_mensagem(self, cenario):
        from contratos.models import Contrato
        from tests.fixtures.factories import ImovelFactory
        imovel = ImovelFactory(imobiliaria=cenario['alfa'])
        imp, msgs = self._confirmar(cenario, self._post(
            imobiliaria_match_id=str(cenario['beta'].pk), imovel_match_id=str(imovel.pk)))
        assert imp.status == 'REVISAO'
        assert not Contrato.objects.filter(numero_contrato='CTR-FIC-1').exists()
        assert any('Imobiliária Alfa Ficticia' in m and 'Imobiliária Beta Ficticia' in m for m in msgs), msgs

    def test_imobiliaria_nova_com_imovel_existente_recusada(self, cenario):
        from core.models import Imobiliaria
        from tests.fixtures.factories import ImovelFactory
        imovel = ImovelFactory(imobiliaria=cenario['alfa'])
        antes = Imobiliaria.objects.count()
        imp, msgs = self._confirmar(cenario, self._post(
            imobiliaria_match_id='', imob_nome='Vendedor Novo Ficticio', imob_tipo_pessoa='PJ',
            imob_cnpj='12.345.678/0001-95', imovel_match_id=str(imovel.pk)))
        assert imp.status == 'REVISAO'
        assert Imobiliaria.objects.count() == antes  # transação desfeita
        assert any('Imobiliária Alfa Ficticia' in m for m in msgs), msgs

    def test_cnpj_ja_cadastrado_editavel_pede_para_escolher(self, cenario):
        from core.models import Imobiliaria
        antes = Imobiliaria.objects.count()
        imp, msgs = self._confirmar(cenario, self._post(
            imobiliaria_match_id='', imob_nome='Outro Nome', imob_tipo_pessoa='PJ',
            imob_cnpj='44555666000199'))
        assert imp.status == 'REVISAO'
        assert Imobiliaria.objects.count() == antes
        assert any('Imobiliária Beta Ficticia' in m and 'Escolha' in m for m in msgs), msgs

    def test_cnpj_de_imobiliaria_sem_acesso_nao_revela_nome(self, cenario):
        from tests.fixtures.factories import ImobiliariaFactory
        ImobiliariaFactory(contabilidade=cenario['contab'], nome='Gama Sem Acesso Ficticia',
                           cnpj='55.666.777/0001-10')
        imp, msgs = self._confirmar(cenario, self._post(
            imobiliaria_match_id='', imob_nome='Outro Nome', imob_tipo_pessoa='PJ',
            imob_cnpj='55.666.777/0001-10'))
        assert imp.status == 'REVISAO'
        assert any('sem permissão' in m or 'não tem permissão' in m for m in msgs), msgs
        assert not any('Gama Sem Acesso' in m for m in msgs)
