"""
D01 (Byte IDT Sicredi), D02 (tipo de emissão Caixa) e D03 (contas com banco e
provedor incoerentes: Off-line + revisão, banco preservado, emissão bloqueada).
Dados fictícios.
"""
import importlib
import json
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.urls import reverse

from core.conta_revisao import classificar
from core.models import ContaBancaria


@pytest.fixture
def imob(db):
    from tests.fixtures.factories import ImobiliariaFactory
    return ImobiliariaFactory()


@pytest.fixture
def su_client(client, django_user_model):
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    return client


def _conta(imob, **kw):
    base = dict(imobiliaria=imob, descricao='Conta fictícia', agencia='3073',
                conta='12345-6', convenio='123456', ativo=True)
    base.update(kw)
    return ContaBancaria.objects.create(**base)


def _incoerente(imob, banco='001', provider='c6'):
    """Grava a incoerência sem passar pelo save() (como estaria no banco antigo)."""
    c = _conta(imob, banco='336', modo_cobranca='online')
    ContaBancaria.objects.filter(pk=c.pk).update(banco=banco, provider=provider,
                                                 modo_cobranca='online')
    c.refresh_from_db()
    return c


def _migrar_0050():
    from django.apps import apps
    mig = importlib.import_module('core.migrations.0050_conta_revisao_d03')
    mig.sinalizar_incoerentes(apps, None)
    return mig


# ── D03: regra ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('banco,provider,modo,prov,revisa', [
    ('336', 'c6', 'online', 'c6', False),          # compatível: mantém On-line
    ('756', 'sicoob', 'online', 'sicoob', False),
    ('077', 'inter', 'online', 'inter', False),
    ('001', 'c6', 'offline', 'pycobranca', True),  # banco sem integração on-line
    ('341', 'sicoob', 'offline', 'pycobranca', True),
    ('336', 'sicoob', 'offline', 'pycobranca', True),  # provedor de outro banco
    ('237', 'pycobranca', 'offline', 'pycobranca', False),  # off-line: mantém
    ('237', 'brcobranca', 'offline', 'pycobranca', False),  # legado: mantém
    ('237', '', 'offline', 'pycobranca', True),    # vazio: revisão
    ('237', 'xpto', 'offline', 'pycobranca', True),  # desconhecido: revisão
])
def test_regra_classificar(banco, provider, modo, prov, revisa):
    m, p, motivo = classificar(banco, provider)
    assert (m, p, bool(motivo)) == (modo, prov, revisa)


# ── D03: migração ───────────────────────────────────────────────────────────

class TestMigracao0050:
    def test_incoerente_vira_offline_com_revisao_e_banco_preservado(self, imob):
        c = _incoerente(imob, banco='001', provider='c6')
        _migrar_0050()
        c.refresh_from_db()
        assert c.banco == '001'                         # nunca troca o banco
        assert (c.agencia, c.conta, c.convenio) == ('3073', '12345-6', '123456')
        assert (c.modo_cobranca, c.provider) == ('offline', 'pycobranca')
        assert c.revisao_pendente is True
        assert 'C6 Bank' in c.revisao_motivo
        assert c.revisao_dados_anteriores == {'banco': '001', 'provider': 'c6',
                                              'modo_cobranca': 'online'}

    def test_compativel_nao_muda(self, imob):
        c = _conta(imob, banco='336', modo_cobranca='online')
        d = _conta(imob, banco='237')
        _migrar_0050()
        c.refresh_from_db(); d.refresh_from_db()
        assert (c.provider, c.modo_cobranca, c.revisao_pendente) == ('c6', 'online', False)
        assert (d.provider, d.modo_cobranca, d.revisao_pendente) == ('pycobranca', 'offline', False)

    def test_reversao_devolve_provider_e_modo(self, imob):
        from django.apps import apps
        c = _incoerente(imob, banco='001', provider='c6')
        mig = _migrar_0050()
        mig.reverter(apps, None)
        c.refresh_from_db()
        assert (c.banco, c.provider, c.modo_cobranca) == ('001', 'c6', 'online')

    def test_0046_e_0050_em_sequencia_nunca_trocam_banco(self, imob):
        from django.apps import apps
        c = _incoerente(imob, banco='341', provider='sicoob')
        importlib.import_module('core.migrations.0046_conta_modo_cobranca').preencher_modo(apps, None)
        _migrar_0050()
        c.refresh_from_db()
        assert c.banco == '341'
        assert c.revisao_pendente is True
        assert c.revisao_dados_anteriores['provider'] == 'sicoob'

    def test_relatorio(self, imob):
        _incoerente(imob, banco='001', provider='c6')
        _migrar_0050()
        out = StringIO()
        call_command('contas_em_revisao', '--verificar', stdout=out)
        txt = out.getvalue()
        assert 'Contas com revisão pendente: 1' in txt
        assert 'antes online/c6 (banco 001)' in txt
        assert 'Contas incoerentes ainda não sinalizadas: 0' in txt


# ── D03: bloqueio da emissão ────────────────────────────────────────────────

class TestBloqueioEmissao:
    def _pendente(self, imob):
        c = _incoerente(imob, banco='001', provider='c6')
        _migrar_0050()
        c.refresh_from_db()
        return c

    def test_servico_recusa_boleto_segunda_via_e_lote(self, imob):
        from financeiro.services.boleto_service import BoletoService
        c = self._pendente(imob)
        svc = BoletoService()
        r = svc.gerar_boleto(SimpleNamespace(pk=1), c)
        assert r['sucesso'] is False and r['revisao_pendente'] is True
        assert 'revisão pendente' in r['erro']
        r = svc.gerar_segunda_via(SimpleNamespace(pk=1), c)
        assert r['sucesso'] is False and r['revisao_pendente'] is True
        lote = svc.gerar_boletos_lote([(SimpleNamespace(pk=7), c)])
        assert lote['gerados'] == 0
        assert 'revisão pendente' in lote['erros_por_parcela'][7]

    def test_parcela_nao_emite(self, imob):
        from tests.fixtures.factories import ParcelaFactory
        c = self._pendente(imob)
        p = ParcelaFactory()
        r = p.gerar_boleto(conta_bancaria=c, enviar_email=False)
        assert r['sucesso'] is False and r['revisao_pendente'] is True
        p.refresh_from_db()
        assert not p.nosso_numero

    def test_conta_sem_revisao_nao_e_bloqueada(self, imob):
        from financeiro.services.boleto_service import erro_conta_em_revisao
        assert erro_conta_em_revisao(_conta(imob, banco='237')) == ''


# ── D03: aviso e conferência no cadastro ────────────────────────────────────

class TestConferencia:
    def _pendente(self, imob):
        c = _incoerente(imob, banco='001', provider='c6')
        _migrar_0050()
        c.refresh_from_db()
        return c

    def test_api_mostra_revisao_sem_segredos(self, su_client, imob):
        c = self._pendente(imob)
        d = su_client.get(reverse('core:api_obter_conta', args=[c.pk])).json()['conta']
        assert d['revisao_pendente'] is True and d['pode_conferir'] is True
        assert d['revisao_dados_anteriores']['provider_nome'] == 'C6 Bank'
        assert set(d['revisao_dados_anteriores']) == {'banco', 'banco_nome', 'provider',
                                                     'provider_nome', 'modo_cobranca'}
        lista = su_client.get(reverse('core:api_listar_contas', args=[imob.pk])).json()['contas']
        assert lista[0]['revisao_pendente'] is True

    def test_salvar_sem_conferir_mantem_bloqueio(self, su_client, imob):
        c = self._pendente(imob)
        r = su_client.post(reverse('core:api_atualizar_conta', args=[c.pk]),
                           json.dumps({'descricao': 'Conta fictícia 2'}),
                           content_type='application/json')
        assert r.status_code == 200
        c.refresh_from_db()
        assert c.revisao_pendente is True and c.banco == '001'

    def test_admin_conclui_conferencia(self, su_client, imob):
        c = self._pendente(imob)
        r = su_client.post(reverse('core:api_atualizar_conta', args=[c.pk]),
                           json.dumps({'revisao_conferida': True}),
                           content_type='application/json')
        assert r.status_code == 200
        c.refresh_from_db()
        assert c.revisao_pendente is False and c.revisao_motivo == ''
        assert c.revisao_dados_anteriores['provider'] == 'c6'   # histórico mantido

    def test_nao_admin_nao_conclui(self, client, django_user_model, imob):
        c = self._pendente(imob)
        u = django_user_model.objects.create_user(username='usuario-ficticio', password='x')
        client.force_login(u)
        r = client.post(reverse('core:api_atualizar_conta', args=[c.pk]),
                        json.dumps({'revisao_conferida': True}),
                        content_type='application/json')
        assert r.status_code == 403
        c.refresh_from_db()
        assert c.revisao_pendente is True

    def test_tela_tem_aviso_e_selo(self, su_client, imob):
        html = su_client.get(reverse('core:editar_imobiliaria', args=[imob.pk])).content.decode()
        assert 'id="revisao-conta"' in html
        assert 'id="revisao_conferida"' in html
        assert 'formData.revisao_conferida = true' in html
        assert '>Revisar</span>' in html
        # texto do servidor entra por textContent (sem innerHTML)
        assert "getElementById('revisao-motivo').textContent" in html


# ── D01: Byte IDT do Sicredi ────────────────────────────────────────────────

def _payload(imob, **kw):
    d = {'imobiliaria_id': imob.pk, 'banco': '748', 'descricao': 'Sicredi fictícia',
         'agencia': '0101', 'conta': '12345', 'convenio': '12345', 'carteira': '1',
         'posto': '01', 'byte_idt': '2', 'layout_cnab': 'CNAB_240'}
    d.update(kw)
    return json.dumps(d)


class TestByteIdt:
    def test_tela_series_e_1_desabilitado(self, su_client, imob):
        html = su_client.get(reverse('core:editar_imobiliaria', args=[imob.pk])).content.decode()
        assert '<option value="0">0 — Beneficiário, série 0</option>' in html
        assert '<option value="1" disabled>1 — Cooperativa (uso exclusivo)</option>' in html
        assert '<option value="2">2 — Beneficiário, padrão</option>' in html
        assert '<option value="9">9 — Beneficiário, série 9</option>' in html
        assert ('Identifica a sequência de geração do Nosso Número. Altere somente conforme '
                'orientação do Sicredi para evitar duplicidades.') in html
        assert "if (bi && !bi.value) bi.value = '2';" in html   # padrão para novas

    @pytest.mark.parametrize('valor', ['0', '2', '9'])
    def test_cria_com_serie_do_beneficiario(self, su_client, imob, valor):
        r = su_client.post(reverse('core:api_criar_conta'), _payload(imob, byte_idt=valor),
                           content_type='application/json')
        assert r.status_code == 200, r.content
        assert ContaBancaria.objects.get(pk=r.json()['conta_id']).byte_idt == valor

    def test_recusa_1_da_cooperativa_na_criacao(self, su_client, imob):
        r = su_client.post(reverse('core:api_criar_conta'), _payload(imob, byte_idt='1'),
                           content_type='application/json')
        assert r.status_code == 400
        assert 'exclusivo da cooperativa' in r.json()['erros']['byte_idt']

    def test_preserva_1_ja_gravado_e_recusa_trocar_para_1(self, su_client, imob):
        legado = _conta(imob, banco='748', posto='01', byte_idt='1')
        r = su_client.post(reverse('core:api_atualizar_conta', args=[legado.pk]),
                           json.dumps({'descricao': 'Outra', 'byte_idt': '1'}),
                           content_type='application/json')
        assert r.status_code == 200
        legado.refresh_from_db()
        assert legado.byte_idt == '1'
        outra = _conta(imob, banco='748', posto='01', byte_idt='2')
        r = su_client.post(reverse('core:api_atualizar_conta', args=[outra.pk]),
                           json.dumps({'byte_idt': '1'}), content_type='application/json')
        assert r.status_code == 400
        outra.refresh_from_db()
        assert outra.byte_idt == '2'


# ── D02: tipo de emissão da Caixa ───────────────────────────────────────────

class TestEmissaoCaixa:
    def _payload(self, imob, **kw):
        d = {'imobiliaria_id': imob.pk, 'banco': '104', 'descricao': 'Caixa fictícia',
             'agencia': '1234', 'conta': '12345', 'convenio': '123456', 'carteira': '1',
             'codigo_beneficiario': '123456', 'layout_cnab': 'CNAB_240'}
        d.update(kw)
        return json.dumps(d)

    def test_cria_com_4_automatico(self, su_client, imob):
        r = su_client.post(reverse('core:api_criar_conta'), self._payload(imob),
                           content_type='application/json')
        assert r.status_code == 200, r.content
        assert ContaBancaria.objects.get(pk=r.json()['conta_id']).emissao == '4'

    def test_preserva_valor_legado(self, su_client, imob):
        c = _conta(imob, banco='104', emissao='2')
        r = su_client.post(reverse('core:api_atualizar_conta', args=[c.pk]),
                           json.dumps({'descricao': 'Outra', 'emissao': '2'}),
                           content_type='application/json')
        assert r.status_code == 200
        c.refresh_from_db()
        assert c.emissao == '2'

    def test_tela_somente_leitura_com_aviso_de_legado(self, su_client, imob):
        html = su_client.get(reverse('core:editar_imobiliaria', args=[imob.pk])).content.decode()
        assert 'id="emissao_exibicao" value="4 — Beneficiário"' in html
        assert 'readonly tabindex="-1"' in html
        assert 'Valor anterior diferente de 4, mantido para revisão.' in html
