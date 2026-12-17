"""
Revisão de UX, entrega 3 — HU-01 (contrato em quatro etapas) e HU-14
(parcelas adicionais / intermediárias).

HU-01
- voltar à etapa 1 e corrigir a entrada não perde comprador, opções das
  parcelas adicionais nem a lista manual;
- contrato sem reforços: a etapa 3 abre em "sem reforços" e cria o contrato
  sem nenhum campo de intermediária;
- hora do último salvamento nas etapas;
- concluir duas vezes (mesmo envio ou envio simultâneo) cria um só contrato;
- cadastro rápido do comprador dentro do assistente, no escopo do operador.

HU-14
- prévia do efeito dos reforços (etapa 3 e tela do contrato) com o mesmo
  cálculo que é gravado, sem gravar nada;
- R$ 80.000 financiados com R$ 10.000 de reforço → R$ 70.000 de amortização
  nas prestações, sem desconto em duplicidade;
- série anual/semestral na tela do contrato; edição respeita o limite de 80%.
"""
import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse

from contratos.models import Contrato, PrestacaoIntermediaria, TipoAmortizacao
from contratos.services.previa_reforcos import simular_reforcos, taxa_ciclo1_das_faixas
from core.hashids_utils import encode_id
from core.models import Comprador, CompradorImobiliaria
from financeiro.models import TipoParcela
from tests.fixtures.factories import (
    AcessoUsuarioFactory, CompradorFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory, SuperUserFactory, UserFactory,
)

pytestmark = pytest.mark.django_db

D = Decimal
WIZ = 'contratos:wizard'


def _url(step):
    return reverse(WIZ, kwargs={'step': step})


@pytest.fixture
def cliente():
    c = Client()
    c.force_login(SuperUserFactory())
    return c


def _basico(comprador, imovel, **kw):
    dados = {
        'imobiliaria': imovel.imobiliaria.pk,
        'comprador': comprador.pk,
        'imovel': imovel.pk,
        'numero_contrato': 'CTR-2026-0901',
        'data_contrato': date.today().isoformat(),
        'data_primeiro_vencimento': (date.today() + timedelta(days=30)).isoformat(),
        'valor_total': '100000',
        'valor_entrada': '20000',
        'numero_parcelas': '60',
        'dia_vencimento': '10',
        'tipo_amortizacao': 'PRICE',
        'tipo_correcao': 'IPCA',
        'prazo_reajuste_meses': '12',
        'tipo_correcao_fallback': 'IGPM',
        'spread_reajuste': '0',
        'reajuste_piso': '0',
        'reajuste_teto': '20',
        'percentual_juros_mora': '1',
        'percentual_multa': '2',
    }
    dados.update(kw)
    return dados


def _juros(taxa='0.5000'):
    return {'juros_count': '1', 'juros_0_ciclo_inicio': '1', 'juros_0_ciclo_fim': '',
            'juros_0_juros_mensal': taxa, 'juros_0_observacoes': ''}


def _ate_etapa3(cliente, comprador=None, imovel=None, **kw):
    imovel = imovel or ImovelFactory()
    comprador = comprador or CompradorFactory()
    r = cliente.post(_url('basico'), _basico(comprador, imovel, **kw))
    assert r.status_code == 302 and r.url.endswith('/juros/'), getattr(r, 'content', b'')[:500]
    r = cliente.post(_url('juros'), _juros())
    assert r.status_code == 302 and r.url.endswith('/intermediarias/')
    return comprador, imovel


def _sessao(cliente):
    return cliente.session['wizard_contrato']


# ═════════════════════════════════════════════════════════════════════════════
# HU-14 — cálculo da prévia
# ═════════════════════════════════════════════════════════════════════════════

class TestSimularReforcos:

    def test_80k_com_10k_reduzindo_prestacao_amortiza_70k_sem_desconto_duplo(self):
        p = simular_reforcos(D('80000'), 60, D('0.5'), TipoAmortizacao.PRICE,
                             [{'valor': '10000.00', 'mes_vencimento': 12}], True)
        assert p['base_prestacoes'] == D('70000.00')
        assert p['com_reforcos']['amortizacao_total'] == D('70000.00')
        assert p['sem_reforcos']['amortizacao_total'] == D('80000.00')
        assert p['principal_total'] == D('80000.00')
        assert p['prestacao_diminui'] is True
        assert p['com_reforcos']['primeira'] < p['sem_reforcos']['primeira']

    def test_sem_reduzir_prestacao_reforco_vem_por_cima(self):
        p = simular_reforcos(D('80000'), 60, D('0.5'), TipoAmortizacao.SAC,
                             [{'valor': '10000.00'}], False)
        assert p['com_reforcos']['amortizacao_total'] == D('80000.00')
        assert p['principal_total'] == D('90000.00')
        assert p['prestacao_diminui'] is False
        assert p['com_reforcos']['primeira'] == p['sem_reforcos']['primeira']

    def test_taxa_do_ciclo1_segue_a_faixa_que_cobre_o_ciclo(self):
        faixas = [{'ciclo_inicio': 1, 'ciclo_fim': 1, 'juros_mensal': '0'},
                  {'ciclo_inicio': 2, 'ciclo_fim': None, 'juros_mensal': '0.7'}]
        assert taxa_ciclo1_das_faixas(faixas) == D('0')
        assert taxa_ciclo1_das_faixas([{'ciclo_inicio': 1, 'ciclo_fim': '', 'juros_mensal': '0.6'}]) == D('0.6')
        assert taxa_ciclo1_das_faixas([]) == D('0')


# ═════════════════════════════════════════════════════════════════════════════
# HU-14 — prévia na etapa 3 do assistente
# ═════════════════════════════════════════════════════════════════════════════

class TestPreviaReforcosAssistente:

    def _previa(self, cliente, **dados):
        return cliente.post(reverse('contratos:wizard_previa_reforcos'), dados)

    def test_previa_bate_com_as_parcelas_gravadas_e_nao_grava(self, cliente):
        _ate_etapa3(cliente)
        dados = {'modo': 'padrao', 'valor': '10000.00', 'mes_inicio': '12',
                 'intervalo_meses': '12', 'numero_ocorrencias': '1',
                 'intermediarias_reduzem_pmt': 'on', 'intermediarias_reajustadas': 'on'}
        r = self._previa(cliente, **dados)
        assert r.status_code == 200, r.content
        previa = r.json()['previa']
        assert previa['com_reforcos']['amortizacao_total'] == '70000.00'
        assert previa['principal_total'] == '80000.00'
        assert previa['prestacao_diminui'] is True
        assert r.json()['meses'] == [12]
        assert Contrato.objects.count() == 0
        assert PrestacaoIntermediaria.objects.count() == 0

        # Grava pelo assistente e compara com o que foi mostrado
        assert cliente.post(_url('intermediarias'), dados).status_code == 302
        cliente.get(_url('preview'))
        cliente.post(_url('salvar'), {'token_envio': _sessao(cliente)['token_envio']})
        contrato = Contrato.objects.get()
        normais = contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by('numero_parcela')
        assert str(normais.first().valor_atual) == previa['com_reforcos']['primeira']
        assert str(normais.last().valor_atual) == previa['com_reforcos']['ultima']
        assert sum(p.amortizacao for p in normais) == D('70000.00')

    def test_reforco_alem_do_prazo_e_recusado(self, cliente):
        _ate_etapa3(cliente)
        r = self._previa(cliente, modo='padrao', valor='5000', mes_inicio='12',
                         intervalo_meses='12', numero_ocorrencias='6')
        assert r.status_code == 400
        assert 'prazo' in ' '.join(r.json()['erros'])

    def test_acima_de_80_por_cento_avisa(self, cliente):
        _ate_etapa3(cliente)
        r = self._previa(cliente, modo='manual', inter_count='1', inter_0_seq='1',
                         inter_0_mes='6', inter_0_valor='70000.00')
        assert r.status_code == 200
        assert '80%' in r.json()['aviso_limite']

    def test_sem_etapa1_recusa(self, cliente):
        r = self._previa(cliente, modo='nenhuma')
        assert r.status_code == 400


# ═════════════════════════════════════════════════════════════════════════════
# HU-01 — etapas, retorno e retomada
# ═════════════════════════════════════════════════════════════════════════════

class TestAssistenteEtapas:

    def test_contrato_sem_reforcos_sem_campos_de_intermediaria(self, cliente):
        _ate_etapa3(cliente)
        r = cliente.get(_url('intermediarias'))
        assert r.context['modo'] == 'nenhuma'
        html = r.content.decode()
        assert 'Este contrato tem parcelas adicionais (reforços)?' in html
        assert 'id="bloco-com-reforcos" hidden' in html

        assert cliente.post(_url('intermediarias'), {'modo': 'nenhuma'}).url.endswith('/preview/')
        cliente.get(_url('preview'))
        r = cliente.post(_url('salvar'), {'token_envio': _sessao(cliente)['token_envio']})
        contrato = Contrato.objects.get()
        assert r.url == reverse('contratos:detalhe', kwargs={'hid': encode_id(contrato.pk)})
        assert contrato.intermediarias.count() == 0
        assert contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).count() == 60

    def test_voltar_da_revisao_e_corrigir_entrada_mantem_o_resto(self, cliente):
        comprador, imovel = _ate_etapa3(cliente)
        cliente.post(_url('intermediarias'), {
            'modo': 'manual', 'inter_count': '2',
            'inter_0_seq': '1', 'inter_0_mes': '6', 'inter_0_valor': '5000.00',
            'inter_1_seq': '2', 'inter_1_mes': '18', 'inter_1_valor': '7000.00',
            'intermediarias_reduzem_pmt': 'on', 'intermediarias_reajustadas': '',
        })
        assert cliente.get(_url('preview')).status_code == 200

        # Volta à etapa 1: o comprador continua selecionado
        r = cliente.get(_url('basico'))
        assert r.context['form'].initial['comprador'] == comprador.pk
        assert r.context['em_andamento'] is True

        # Corrige a entrada
        r = cliente.post(_url('basico'), _basico(comprador, imovel, valor_entrada='25000'))
        assert r.status_code == 302
        sess = _sessao(cliente)
        assert D(sess['basico']['valor_entrada']) == D('25000')
        assert sess['basico']['comprador'] == comprador.pk
        assert sess['basico']['intermediarias_reduzem_pmt'] is True
        assert sess['basico']['intermediarias_reajustadas'] is False
        assert len(sess['intermediarias_lista']) == 2

        # A etapa 3 mostra a lista manual já informada
        r = cliente.get(_url('intermediarias'))
        assert r.context['modo'] == 'manual'
        assert r.context['tipo_reforco'] == 'personalizado'
        assert [row['mes_vencimento'] for row in r.context['manual_rows']] == [6, 18]

        r = cliente.get(_url('preview'))
        assert r.context['partes']['comprador'] == comprador
        assert r.context['resumo']['valor_entrada'] == D('25000.00')

    def test_hora_do_ultimo_salvamento(self, cliente):
        r = cliente.get(_url('basico'))
        assert 'Nada guardado ainda' in r.content.decode()
        _ate_etapa3(cliente)
        r = cliente.get(_url('intermediarias'))
        assert r.context['wizard_salvo_em'] is not None
        html = r.content.decode()
        assert 'Dados guardados às' in html
        assert '3. Parcelas adicionais' in html and '4. Revisar e criar' in html

    def test_descartar_limpa_o_preenchimento(self, cliente):
        _ate_etapa3(cliente)
        r = cliente.post(_url('descartar'))
        assert r.status_code == 302
        assert 'wizard_contrato' not in cliente.session


class TestConcluirUmaVez:

    def _ate_revisao(self, cliente):
        _ate_etapa3(cliente)
        cliente.post(_url('intermediarias'), {'modo': 'nenhuma'})
        cliente.get(_url('preview'))
        return _sessao(cliente)['token_envio']

    def test_reenvio_do_mesmo_token_leva_ao_contrato_ja_criado(self, cliente):
        token = self._ate_revisao(cliente)
        r1 = cliente.post(_url('salvar'), {'token_envio': token})
        r2 = cliente.post(_url('salvar'), {'token_envio': token})
        contrato = Contrato.objects.get()
        destino = reverse('contratos:detalhe', kwargs={'hid': encode_id(contrato.pk)})
        assert r1.url == destino and r2.url == destino
        msgs = [str(m) for m in r2.wsgi_request._messages]
        assert any('Nenhum contrato novo foi criado' in m for m in msgs)

    def test_envio_simultaneo_cria_um_so_contrato(self, cliente):
        token = self._ate_revisao(cliente)
        # Os dois pedidos leram a mesma sessão antes de o primeiro terminar.
        s = cliente.session
        copia = dict(s['wizard_contrato'])
        assert cliente.post(_url('salvar'), {'token_envio': token}).status_code == 302
        s = cliente.session
        s['wizard_contrato'] = copia
        s.pop('wizard_contrato_concluido', None)
        s.save()

        r = cliente.post(_url('salvar'), {'token_envio': token})

        contrato = Contrato.objects.get()
        assert r.url == reverse('contratos:detalhe', kwargs={'hid': encode_id(contrato.pk)})
        msgs = [str(m) for m in r.wsgi_request._messages]
        assert any('já tinha sido criado' in m for m in msgs)
        assert not any('{' in m for m in msgs)  # sem dicionário de erro cru
        assert 'wizard_contrato' not in cliente.session

    def test_erro_ao_criar_mostra_mensagem_legivel_e_mantem_dados(self, cliente):
        token = self._ate_revisao(cliente)
        # Outro contrato (de outro imóvel) ocupa o número escolhido
        ContratoFactory(numero_contrato='CTR-2026-0901')
        r = cliente.post(_url('salvar'), {'token_envio': token})
        assert r.url.endswith('/preview/')
        msgs = [str(m) for m in r.wsgi_request._messages]
        assert any(m.startswith('O contrato não foi criado:') and '{' not in m for m in msgs)
        assert 'basico' in _sessao(cliente)
        assert Contrato.objects.count() == 1


# ═════════════════════════════════════════════════════════════════════════════
# HU-01 — cadastro rápido do comprador
# ═════════════════════════════════════════════════════════════════════════════

class TestCompradorRapido:

    URL = 'contratos:wizard_comprador_rapido'

    def _operador(self):
        imob = ImobiliariaFactory()
        user = UserFactory()
        AcessoUsuarioFactory(usuario=user, imobiliaria=imob, contabilidade=imob.contabilidade)
        c = Client()
        c.force_login(user)
        return c, user, imob

    def test_cadastra_vincula_e_fica_disponivel_no_assistente(self):
        from contratos.forms import ContratoWizardBasicoForm
        c, user, imob = self._operador()
        r = c.post(reverse(self.URL), {'tipo_pessoa': 'PF', 'nome': 'Maria Rápida',
                                       'cpf': '123.456.789-09', 'celular': '(31) 99999-0000'})
        assert r.status_code == 201, r.content
        comprador = Comprador.objects.get(nome='Maria Rápida')
        assert r.json()['comprador']['id'] == comprador.pk
        assert CompradorImobiliaria.objects.filter(comprador=comprador, imobiliaria=imob).exists()
        assert comprador in ContratoWizardBasicoForm(user=user).fields['comprador'].queryset

    def test_sem_cpf_devolve_erro_do_campo_sem_gravar(self):
        c, _, _ = self._operador()
        r = c.post(reverse(self.URL), {'tipo_pessoa': 'PF', 'nome': 'Sem CPF'})
        assert r.status_code == 400
        assert 'cpf' in r.json()['erros']
        assert not Comprador.objects.filter(nome='Sem CPF').exists()

    def test_imobiliaria_fora_do_escopo_e_recusada(self):
        c, user, _ = self._operador()
        segunda = ImobiliariaFactory()
        AcessoUsuarioFactory(usuario=user, imobiliaria=segunda, contabilidade=segunda.contabilidade)
        outra = ImobiliariaFactory()  # sem acesso
        r = c.post(reverse(self.URL), {'tipo_pessoa': 'PF', 'nome': 'Fora', 'cpf': '123.456.789-09',
                                       'imobiliarias_vinculo': outra.pk})
        assert r.status_code == 400
        assert not Comprador.objects.filter(nome='Fora').exists()


# ═════════════════════════════════════════════════════════════════════════════
# HU-14 — tela de parcelas adicionais do contrato
# ═════════════════════════════════════════════════════════════════════════════

def _contrato_80k(reduzem=True):
    # 100.000 − 20.000 de entrada = 80.000 financiados em 12 parcelas, sem juros
    c = ContratoFactory(valor_entrada=D('20000.00'), intermediarias_reduzem_pmt=reduzem)
    c.recalcular_amortizacao()
    return c


def _post(cliente, url, **corpo):
    return cliente.post(url, json.dumps(corpo), content_type='application/json')


class TestTelaParcelasAdicionais:

    def _criar_url(self, c):
        return reverse('contratos:intermediarias_criar', kwargs={'contrato_hid': encode_id(c.pk)})

    def test_previa_mostra_efeito_e_bate_com_o_gravado(self, cliente):
        c = _contrato_80k()
        antes = {p.pk: p.valor_atual for p in c.parcelas.all()}
        r = _post(cliente, self._criar_url(c), mes_vencimento=6, valor='10000.00', previa=True)
        assert r.status_code == 200, r.content
        impacto = r.json()['impacto']
        assert impacto['efeito_prestacao'] == 'diminui'
        assert D(impacto['reforcos_antes']) == 0 and D(impacto['reforcos_depois']) == D('10000')
        assert D(impacto['base_prestacoes_antes']) == D('80000')
        assert D(impacto['base_prestacoes_depois']) == D('70000')
        assert impacto['reforcos_depois_fmt'] == 'R$ 10.000,00'
        # nada gravado
        assert c.intermediarias.count() == 0
        assert {p.pk: p.valor_atual for p in c.parcelas.all()} == antes

        r = _post(cliente, self._criar_url(c), mes_vencimento=6, valor='10000.00')
        assert r.json()['sucesso']
        primeira = c.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by('numero_parcela').first()
        assert str(primeira.valor_atual) == impacto['prestacao_depois']
        normais = c.parcelas.filter(tipo_parcela=TipoParcela.NORMAL)
        assert sum(p.amortizacao for p in normais) == D('70000.00')

    def test_contrato_que_nao_reduz_informa_que_a_prestacao_nao_muda(self, cliente):
        c = _contrato_80k(reduzem=False)
        r = _post(cliente, self._criar_url(c), mes_vencimento=6, valor='10000.00', previa=True)
        impacto = r.json()['impacto']
        assert r.json()['recalcula'] is False
        assert impacto['efeito_prestacao'] == 'igual'
        assert D(impacto['base_prestacoes_depois']) == D('80000')
        assert c.intermediarias.count() == 0

    def test_serie_anual_cria_varios_reforcos(self, cliente):
        c = _contrato_80k()
        c.numero_parcelas = 36
        Contrato.objects.filter(pk=c.pk).update(numero_parcelas=36)
        r = _post(cliente, self._criar_url(c), mes_vencimento=12, valor='5000.00',
                  intervalo_meses=12, ocorrencias=3)
        assert r.status_code == 200, r.content
        assert r.json()['quantidade_criada'] == 3
        assert list(c.intermediarias.order_by('numero_sequencial')
                    .values_list('numero_sequencial', 'mes_vencimento')) == [(1, 12), (2, 24), (3, 36)]

    def test_serie_alem_do_prazo_nao_grava_nada(self, cliente):
        c = _contrato_80k()  # 12 parcelas
        r = _post(cliente, self._criar_url(c), mes_vencimento=6, valor='1000.00',
                  intervalo_meses=6, ocorrencias=3)
        assert r.status_code == 400
        assert c.intermediarias.count() == 0

    def test_editar_acima_de_80_por_cento_e_recusado(self, cliente):
        c = _contrato_80k()
        inter = PrestacaoIntermediaria.objects.create(
            contrato=c, numero_sequencial=1, mes_vencimento=6, valor=D('10000.00'))
        url = reverse('contratos:intermediarias_atualizar', kwargs={'hid': encode_id(inter.pk)})
        r = _post(cliente, url, valor='70000.00')
        assert r.status_code == 400
        assert '80%' in r.json()['erro']
        inter.refresh_from_db()
        assert inter.valor == D('10000.00')

    def test_tela_usa_o_novo_rotulo_e_explica_a_regra(self, cliente):
        c = _contrato_80k()
        r = cliente.get(reverse('contratos:intermediarias_listar', kwargs={'contrato_hid': encode_id(c.pk)}))
        html = r.content.decode()
        assert 'Parcelas adicionais (intermediárias)' in html
        assert 'reduzem a prestação mensal' in html
        assert 'Ver efeito antes de salvar' in html
