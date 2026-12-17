"""
D36 — quadra e lote como campos próprios do imóvel.

Cobre: extrator conservador (exemplos da decisão), migração de dados (preserva a
identificação, deixa o duvidoso em branco), duplicidade e desmembramento no
formulário, filtros por quadra/lote e "a revisar", ordenação natural dos lotes,
relatório por imobiliária e exibição (descricao_lote) com recaída na identificação.
"""
import importlib
from decimal import Decimal
from io import StringIO

import pytest
from django.apps import apps as django_apps
from django.core.management import call_command
from django.urls import reverse

from core.forms import ImovelForm
from core.models import Imovel
from core.quadra_lote import (
    chave_ordem, extrair_quadra_lote, normalizar_codigo,
)
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
)


# ─── Extrator ────────────────────────────────────────────────────────────────

class TestExtrator:
    @pytest.mark.parametrize('texto, esperado', [
        # Exemplos da decisão (automáticos)
        ('Qd 3 Lt 12', ('3', '12')),
        ('Quadra A Lote 09', ('A', '09')),
        ('Lote 09 QD C', ('C', '09')),
        ('Q. 04 L. 12-A', ('04', '12-A')),
        # Variações comuns do cadastro
        ('Quadra 1, Lote 5', ('1', '5')),
        ('Lote 13, Quadra C', ('C', '13')),
        ('Qd. 02 Lt. 05', ('02', '05')),
        ('QD05 LT10', ('05', '10')),
        ('Lote nº 7 Quadra 2', ('2', '7')),
        ('Lote 12-A Quadra 03-B', ('03-B', '12-A')),
        ('quadra a1 lote 4', ('A1', '4')),
    ])
    def test_identifica_automaticamente(self, texto, esperado):
        assert extrair_quadra_lote(texto) == esperado

    @pytest.mark.parametrize('texto', [
        # Exemplos da decisão (revisão manual)
        'Lotes 10 e 11 Quadra B',
        'Terreno próximo à praça',
        # Na dúvida, não preenche
        'Lote 10 e 11 Qd 2',
        'Quadra A Lote 10/11',
        'Quadra A Lote 13 e Quadra B Lote 2',
        'Quadra Sul Lote 5',          # "Sul" não é código de quadra
        'Rua L 5 Q 3',                # prefixo de uma letra sem ponto
        'Lote 15',                    # sem quadra
        'Quadra 4',                   # sem lote
        'Apt 301',
        '',
        None,
    ])
    def test_duvidoso_fica_em_branco(self, texto):
        assert extrair_quadra_lote(texto) is None

    def test_normalizacao_de_codigo(self):
        assert normalizar_codigo('09') == normalizar_codigo('9') == '9'
        assert normalizar_codigo('012-a') == '12-A'
        assert normalizar_codigo(' a ') == 'A'

    def test_chave_de_ordenacao_natural(self):
        lotes = ['10', '2', '12-A', '12', '13', 'A', '1', '02-B']
        ordenados = sorted(lotes, key=lambda lt: chave_ordem('1', lt))
        assert ordenados == ['1', '2', '02-B', '10', '12', '12-A', '13', 'A']
        # Sem quadra/lote vai para o fim.
        assert chave_ordem('', '') > chave_ordem('Z', '999')


# ─── Migração de dados ───────────────────────────────────────────────────────

@pytest.mark.django_db
class TestMigracaoDeDados:
    def _rodar_migracao(self):
        mod = importlib.import_module('core.migrations.0037_imovel_quadra_lote')
        mod.preencher_quadra_lote(django_apps, None)

    def test_preenche_quadra_e_lote_e_preserva_identificacao(self):
        textos = {
            'Qd 3 Lt 12': ('3', '12'),
            'Quadra A Lote 09': ('A', '09'),
            'Lote 09 QD C': ('C', '09'),
            'Q. 04 L. 12-A': ('04', '12-A'),
            'Lotes 10 e 11 Quadra B': ('', ''),
            'Terreno próximo à praça': ('', ''),
        }
        imob = ImobiliariaFactory()
        criados = {t: ImovelFactory(imobiliaria=imob, identificacao=t) for t in textos}
        # Estado anterior à migração: campos novos vazios e sem chave de ordem.
        Imovel.objects.update(quadra='', lote='', ordem_lote='')

        self._rodar_migracao()

        for texto, (quadra, lote) in textos.items():
            im = Imovel.objects.get(pk=criados[texto].pk)
            assert (im.quadra, im.lote) == (quadra, lote), texto
            assert im.identificacao == texto  # descrição original intacta
            assert im.ordem_lote == chave_ordem(quadra, lote, im.complemento)

    def test_nao_sobrescreve_quadra_lote_ja_preenchidos(self):
        im = ImovelFactory(identificacao='Qd 3 Lt 12', quadra='7', lote='1')
        self._rodar_migracao()
        im.refresh_from_db()
        assert (im.quadra, im.lote) == ('7', '1')


@pytest.mark.django_db
class TestMigracaoComplementoDoLote:
    """0038: adiciona complemento_lote vazio e recalcula a ordem sem o
    complemento do endereço; não move nada do endereço para o lote."""

    def _mod(self):
        return importlib.import_module('core.migrations.0038_imovel_complemento_lote')

    def test_nao_move_complemento_do_endereco_e_recalcula_ordem(self):
        im = ImovelFactory(quadra='4', lote='12-A', complemento='Casa 02')
        # Estado deixado pela 0037: ordem calculada com o complemento do endereço.
        Imovel.objects.filter(pk=im.pk).update(ordem_lote=chave_ordem('4', '12-A', 'Casa 02'))
        self._mod().ordem_pelo_complemento_do_lote(django_apps, None)
        im.refresh_from_db()
        assert (im.quadra, im.lote) == ('4', '12-A')  # sufixo segue no lote
        assert im.complemento_lote == ''
        assert im.complemento == 'Casa 02'
        assert im.ordem_lote == chave_ordem('4', '12-A', '')

    def test_reversao_volta_ao_calculo_anterior(self):
        im = ImovelFactory(quadra='4', lote='12', complemento='Casa 02')
        self._mod().ordem_pelo_complemento_do_endereco(django_apps, None)
        im.refresh_from_db()
        assert im.ordem_lote == chave_ordem('4', '12', 'Casa 02')


# ─── Formulário: duplicidade e desmembramento ────────────────────────────────

def _dados_form(imob, **extra):
    dados = {
        'imobiliaria': imob.pk, 'tipo': 'LOTE', 'identificacao': 'Lote novo',
        'loteamento': 'Jardim Sul', 'quadra': 'A', 'lote': '09', 'complemento_lote': '',
        'complemento': '',
        'area': '300', 'disponivel': 'on',
    }
    dados.update(extra)
    return dados


@pytest.mark.django_db
class TestDuplicidade:
    def test_mesmo_lote_no_mesmo_loteamento_e_bloqueado(self):
        imob = ImobiliariaFactory()
        ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', quadra='A', lote='09')
        form = ImovelForm(data=_dados_form(imob))
        assert not form.is_valid()
        assert 'lote' in form.errors
        assert 'desmembramento' in form.errors['lote'][0]

    def test_zeros_a_esquerda_e_maiusculas_contam_como_mesmo_lote(self):
        imob = ImobiliariaFactory()
        ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', quadra='a', lote='9')
        form = ImovelForm(data=_dados_form(imob, loteamento='jardim sul', quadra='A', lote='009'))
        assert not form.is_valid()
        assert 'lote' in form.errors

    def test_desmembramento_com_complemento_do_lote_diferente_e_permitido(self):
        imob = ImobiliariaFactory()
        ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', quadra='A', lote='09',
                      complemento_lote='parte A')
        assert ImovelForm(data=_dados_form(imob, complemento_lote='parte B')).is_valid()
        # Mesmo complemento do lote (sem diferenciar maiúsculas/espaços) é duplicado.
        form = ImovelForm(data=_dados_form(imob, complemento_lote='  PARTE   a '))
        assert not form.is_valid()
        assert 'complemento do lote' in form.errors['lote'][0]

    def test_complemento_do_endereco_nao_interfere_na_duplicidade(self):
        """'Casa 02' é endereço: não separa nem junta lotes."""
        imob = ImobiliariaFactory()
        ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', quadra='C', lote='09',
                      complemento_lote='A', complemento='Casa 01')
        # Mesmo lote e complemento do lote, outro complemento de endereço: duplicado.
        form = ImovelForm(data=_dados_form(imob, quadra='C', lote='09', complemento_lote='A',
                                           complemento='Casa 02'))
        assert not form.is_valid()
        assert 'lote' in form.errors
        # Complemento de endereço igual, complemento do lote diferente: permitido.
        form = ImovelForm(data=_dados_form(imob, quadra='C', lote='09', complemento_lote='B',
                                           complemento='Casa 01'))
        assert form.is_valid(), form.errors
        # O complemento do endereço não serve mais para diferenciar o desmembramento.
        form = ImovelForm(data=_dados_form(imob, quadra='C', lote='09', complemento_lote='',
                                           complemento='A'))
        assert form.is_valid(), form.errors  # lote 09 sem complemento ainda não existe
        form.save()
        form = ImovelForm(data=_dados_form(imob, quadra='C', lote='09', complemento_lote='',
                                           complemento='Casa 02'))
        assert not form.is_valid()

    def test_salvar_guarda_os_dois_complementos_separados(self):
        imob = ImobiliariaFactory()
        form = ImovelForm(data=_dados_form(imob, quadra='C', lote='09', complemento_lote=' A ',
                                           complemento='Casa 02'))
        assert form.is_valid(), form.errors
        im = form.save()
        im.refresh_from_db()
        assert (im.complemento_lote, im.complemento) == ('A', 'Casa 02')
        assert im.ordem_lote == chave_ordem('C', '09', 'A')

    def test_formulario_separa_complemento_do_lote_e_do_endereco(self):
        from crispy_forms.utils import render_crispy_form
        html = render_crispy_form(ImovelForm())
        assert 'Complemento do lote' in html
        # O complemento do endereço volta para o card de endereço.
        assert html.index('name="complemento_lote"') < html.index('name="cep"') \
            < html.index('name="complemento"')

    def test_outro_loteamento_outra_imobiliaria_ou_inativo_nao_conflitam(self):
        imob = ImobiliariaFactory()
        ImovelFactory(imobiliaria=imob, loteamento='Jardim Norte', quadra='A', lote='09')
        ImovelFactory(loteamento='Jardim Sul', quadra='A', lote='09')  # outra imobiliária
        ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', quadra='A', lote='09', ativo=False)
        assert ImovelForm(data=_dados_form(imob)).is_valid()

    def test_editar_o_proprio_imovel_nao_conflita(self):
        imob = ImobiliariaFactory()
        im = ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', quadra='A', lote='09')
        assert ImovelForm(data=_dados_form(imob), instance=im).is_valid()

    def test_sem_quadra_ou_lote_nao_valida_duplicidade(self):
        imob = ImobiliariaFactory()
        ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', quadra='A', lote='')
        assert ImovelForm(data=_dados_form(imob, lote='')).is_valid()

    def test_salvar_guarda_texto_e_chave_de_ordem(self):
        imob = ImobiliariaFactory()
        form = ImovelForm(data=_dados_form(imob, quadra=' 03-B ', lote='012-A'))
        assert form.is_valid(), form.errors
        im = form.save()
        im.refresh_from_db()
        assert (im.quadra, im.lote) == ('03-B', '012-A')  # texto preservado
        assert im.ordem_lote == chave_ordem('03-B', '012-A', '')

    def test_ordem_nao_usa_complemento_do_endereco(self):
        im = ImovelFactory(quadra='1', lote='2', complemento='Casa 02')
        assert im.ordem_lote == chave_ordem('1', '2', '')


# ─── Lista/mapa: filtros, ordenação e isolamento ─────────────────────────────

URL = 'core:listar_imoveis'


@pytest.fixture
def cenario(db):
    acesso = AcessoUsuarioFactory()
    imob = acesso.imobiliaria
    outra = ImobiliariaFactory()
    coord = {'latitude': Decimal('-19.46'), 'longitude': Decimal('-44.24')}
    lt = {
        'l10': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Dez',
                             quadra='A', lote='10', **coord),
        'l2': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Dois',
                            quadra='A', lote='2', **coord),
        'l12a': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Doze A',
                              quadra='A', lote='12-A', **coord),
        'l12': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Doze',
                             quadra='A', lote='12', **coord),
        'b05': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Qd B Lt 5',
                             quadra='B', lote='05', **coord),
        # Ainda sem campos (texto antigo): filtro cai na identificação.
        'antigo': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul',
                                identificacao='Quadra A Lote 2', quadra='', lote='', **coord),
        'revisar': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul',
                                 identificacao='Lotes 10 e 11 Quadra B', quadra='', lote=''),
        'casa': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', tipo='CASA',
                              identificacao='Casa 3', quadra='', lote=''),
        'alheio': ImovelFactory(imobiliaria=outra, loteamento='Jardim Sul', identificacao='Alheio',
                                quadra='A', lote='2', **coord),
        'alheio_rev': ImovelFactory(imobiliaria=outra, loteamento='Jardim Sul',
                                    identificacao='Terreno próximo à praça', quadra='', lote=''),
    }
    return {'usuario': acesso.usuario, 'imob': imob, 'outra': outra, 'lotes': lt}


def _get(client, cenario, **params):
    client.force_login(cenario['usuario'])
    resp = client.get(reverse(URL), params)
    assert resp.status_code == 200
    return resp


def _ids(resp):
    return {im.pk for im in resp.context['imoveis']}


@pytest.mark.django_db
class TestFiltrosEOrdenacao:
    def test_filtro_por_quadra_e_lote_usa_campo_e_identificacao_antiga(self, client, cenario):
        lt = cenario['lotes']
        resp = _get(client, cenario, quadra='a', lote='02')
        assert _ids(resp) == {lt['l2'].pk, lt['antigo'].pk}
        assert {im.pk for im in resp.context['todos_imoveis_mapa']} == {lt['l2'].pk, lt['antigo'].pk}

    def test_filtro_por_lote_com_sufixo(self, client, cenario):
        lt = cenario['lotes']
        assert _ids(_get(client, cenario, lote='12-A')) == {lt['l12a'].pk}
        assert _ids(_get(client, cenario, lote='12')) == {lt['l12'].pk}

    def test_filtro_lote_com_sufixo_acha_complemento_do_lote(self, client, cenario):
        lt = cenario['lotes']
        imob = cenario['imob']
        parte_a = ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Doze parte',
                                quadra='A', lote='12', complemento_lote='a', complemento='Casa 02')
        ids = _ids(_get(client, cenario, lote='12-A'))
        assert ids == {lt['l12a'].pk, parte_a.pk}
        # O complemento do endereço não é procurado como complemento do lote.
        assert parte_a.pk not in _ids(_get(client, cenario, lote='12-Casa'))

    def test_filtro_a_revisar_so_lotes_e_terrenos_do_escopo(self, client, cenario):
        lt = cenario['lotes']
        resp = _get(client, cenario, quadra_lote='revisar')
        assert _ids(resp) == {lt['antigo'].pk, lt['revisar'].pk}
        assert 'Quadra e lote: A revisar' in resp.context['filtros_ativos']
        assert 'Quadra e lote a revisar' in resp.content.decode()

    def test_ordenacao_natural_dos_lotes(self, client, cenario):
        lt = cenario['lotes']
        resp = _get(client, cenario, quadra='A')
        ordem = [im.pk for im in resp.context['imoveis'] if im.quadra]
        assert ordem == [lt['l2'].pk, lt['l10'].pk, lt['l12'].pk, lt['l12a'].pk]

    def test_isolamento_nos_filtros(self, client, cenario):
        lt = cenario['lotes']
        for params in ({'quadra': 'A', 'lote': '2'}, {'quadra_lote': 'revisar'}, {}):
            ids = _ids(_get(client, cenario, **params))
            assert lt['alheio'].pk not in ids
            assert lt['alheio_rev'].pk not in ids


# ─── Relatório ───────────────────────────────────────────────────────────────

@pytest.mark.django_db
class TestRelatorio:
    def test_relatorio_lista_por_imobiliaria(self, cenario):
        lt = cenario['lotes']
        saida = StringIO()
        call_command('relatorio_quadra_lote', '--imobiliaria', str(cenario['imob'].pk), stdout=saida)
        texto = saida.getvalue()
        assert 'Lotes 10 e 11 Quadra B' in texto
        assert f'#{lt["revisar"].pk}' in texto
        assert 'Terreno próximo à praça' not in texto  # outra imobiliária
        assert 'Casa 3' not in texto                    # casa não tem quadra/lote
        assert '2 imóvel(is)' in texto

    def test_relatorio_csv_todas(self, cenario):
        saida = StringIO()
        call_command('relatorio_quadra_lote', '--csv', stdout=saida)
        linhas = saida.getvalue().strip().splitlines()
        assert linhas[0].startswith('imobiliaria_id,')
        assert len(linhas) == 1 + 3


# ─── Exibição ────────────────────────────────────────────────────────────────

@pytest.mark.django_db
class TestExibicao:
    def test_descricao_lote_com_complemento_do_lote(self):
        # Exemplo da decisão: identificação comercial "Quadra C — Lote 09-A".
        im = ImovelFactory(identificacao='Lt 9 qd C', quadra='C', lote='09', complemento_lote='A',
                           complemento='Casa 02', loteamento='Jardim das Palmeiras')
        assert im.descricao_lote == 'Quadra C — Lote 09-A'
        assert str(im) == 'Jardim das Palmeiras - Quadra C — Lote 09-A'

    def test_descricao_lote_complemento_com_espaco(self):
        im = ImovelFactory(quadra='A', lote='09', complemento_lote='parte A')
        assert im.descricao_lote == 'Quadra A — Lote 09 parte A'

    def test_complemento_do_endereco_nao_entra_na_descricao(self):
        im = ImovelFactory(quadra='A', lote='09', complemento_lote='', complemento='Casa 02')
        assert im.descricao_lote == 'Quadra A — Lote 09'

    def test_descricao_lote_cai_para_identificacao(self):
        im = ImovelFactory(identificacao='Terreno próximo à praça', quadra='', lote='',
                           complemento='Casa 2', loteamento='')
        assert im.descricao_lote == 'Terreno próximo à praça'
        assert str(im) == 'Terreno próximo à praça'

    def test_tag_de_notificacao_usa_quadra_lote(self):
        from financeiro.models import Parcela
        from notificacoes.boleto_notificacao import BoletoNotificacaoService
        contrato = ContratoFactory(imovel=ImovelFactory(identificacao='Qd 3 Lt 12', quadra='3',
                                                        lote='12', complemento=''))
        parcela = Parcela.objects.filter(contrato=contrato).order_by('numero_parcela').first()
        assert parcela is not None
        ctx = BoletoNotificacaoService().montar_contexto(parcela)
        assert ctx['IMOVEL'] == 'Quadra 3 — Lote 12'

    def test_tag_de_notificacao_sem_campos_mantem_identificacao(self):
        from financeiro.models import Parcela
        from notificacoes.boleto_notificacao import BoletoNotificacaoService
        contrato = ContratoFactory(imovel=ImovelFactory(identificacao='Lote 15, Quadra 3',
                                                        quadra='', lote=''))
        parcela = Parcela.objects.filter(contrato=contrato).order_by('numero_parcela').first()
        ctx = BoletoNotificacaoService().montar_contexto(parcela)
        assert ctx['IMOVEL'] == 'Lote 15, Quadra 3'

    def test_lista_e_detalhe_do_contrato_mostram_quadra_e_lote(self, client):
        from core.templatetags.hashid_tags import hashid_filter
        acesso = AcessoUsuarioFactory()
        contrato = ContratoFactory(
            imobiliaria=acesso.imobiliaria,
            imovel=ImovelFactory(imobiliaria=acesso.imobiliaria, identificacao='Lote 09 QD C',
                                 quadra='C', lote='09', complemento=''))
        client.force_login(acesso.usuario)
        resp = client.get(reverse('contratos:listar'))
        assert resp.status_code == 200
        assert 'Quadra C — Lote 09' in resp.content.decode()
        resp = client.get(reverse('contratos:detalhe', args=[hashid_filter(contrato.pk)]))
        assert resp.status_code == 200
        assert 'Quadra C — Lote 09' in resp.content.decode()
