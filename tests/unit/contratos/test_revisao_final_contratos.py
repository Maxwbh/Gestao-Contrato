"""
Revisão final (hml → main) — app contratos.

1. Índice utilizado: a tela de retificação e a mensagem de bloqueio de
   edição/exclusão só exibem reajustes (contrato, ciclo, %, data) das
   imobiliárias do usuário; os demais viram contagem. O bloqueio continua
   global.
2. Pagamento de intermediária exige forma de pagamento válida (antes caía em
   DINHEIRO silenciosamente) e o modal oferece as opções do HistoricoPagamento.
3. criar_intermediaria rejeita ocorrências acima da capacidade restante e
   intervalo negativo antes de montar a lista de meses.
4. atualizar/excluir intermediária verificam o tenant na própria view (não só
   no middleware).
"""
import json
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory
from django.urls import reverse

from contratos import views
from contratos.models import IndiceReajuste, PrestacaoIntermediaria
from core.hashids_utils import encode_id
from financeiro.models import HistoricoPagamento
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImovelFactory, ReajusteFactory,
    SuperUserFactory, UserFactory,
)

pytestmark = pytest.mark.django_db


# ─── Item 1: reajustes de outras imobiliárias não são exibidos ──────────────

@pytest.fixture
def cenario_indice():
    staff = UserFactory(is_staff=True, is_superuser=False)
    acesso = AcessoUsuarioFactory(usuario=staff)
    staff.user_permissions.add(*Permission.objects.filter(
        content_type__app_label='contratos',
        codename__in=['view_indicereajuste', 'change_indicereajuste',
                      'delete_indicereajuste', 'retificar_indice']))
    proprio = ContratoFactory(numero_contrato='PROPRIO-A-001',
                              imovel=ImovelFactory(imobiliaria=acesso.imobiliaria))
    outro = ContratoFactory(numero_contrato='SEGREDO-B-001')
    assert outro.imobiliaria_id != acesso.imobiliaria_id
    for contrato in (proprio, outro):
        ReajusteFactory(contrato=contrato, indice_tipo='IPCA', aplicado=True,
                        periodo_referencia_inicio=date(2025, 1, 1),
                        periodo_referencia_fim=date(2025, 12, 1))
    idx = IndiceReajuste.objects.create(tipo_indice='IPCA', ano=2025, mes=6, valor=Decimal('0.5'))
    c = Client()
    c.force_login(staff)
    return {'client': c, 'idx': idx, 'staff': staff}


class TestIndiceUtilizadoIsolamento:

    def test_retificar_nao_exibe_contrato_de_outra_imobiliaria(self, cenario_indice):
        idx = cenario_indice['idx']
        r = cenario_indice['client'].get(reverse('contratos:indices_retificar',
                                                 args=[encode_id(idx.pk)]))
        assert r.status_code == 200
        html = r.content.decode()
        assert 'SEGREDO-B-001' not in html
        assert 'PROPRIO-A-001' in html
        assert '1 contrato(s) de outras imobiliárias' in html
        # o total (global) continua informado
        assert 'utilizado em 2 reajuste(s)' in html

    @pytest.mark.parametrize('rota', ['contratos:indices_editar', 'contratos:indices_excluir'])
    def test_bloqueio_global_mas_mensagem_sem_outra_imobiliaria(self, cenario_indice, rota):
        idx = cenario_indice['idx']
        r = cenario_indice['client'].get(reverse(rota, args=[encode_id(idx.pk)]))
        assert r.status_code == 302  # bloqueado: conta todos os reajustes
        msgs = ' '.join(str(m) for m in get_messages(r.wsgi_request))
        assert '2 reajuste(s) aplicado(s)' in msgs
        assert 'SEGREDO-B-001' not in msgs
        assert 'PROPRIO-A-001' in msgs
        assert '1 contrato(s) de outras imobiliárias' in msgs

    def test_bloqueio_vale_mesmo_so_com_reajuste_de_outra_imobiliaria(self):
        staff = UserFactory(is_staff=True, is_superuser=False)
        AcessoUsuarioFactory(usuario=staff)
        staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='contratos',
            codename__in=['view_indicereajuste', 'change_indicereajuste']))
        ReajusteFactory(contrato=ContratoFactory(numero_contrato='SEGREDO-B-002'),
                        indice_tipo='IPCA', aplicado=True,
                        periodo_referencia_inicio=date(2025, 1, 1),
                        periodo_referencia_fim=date(2025, 12, 1))
        idx = IndiceReajuste.objects.create(tipo_indice='IPCA', ano=2025, mes=6,
                                            valor=Decimal('0.5'))
        c = Client()
        c.force_login(staff)
        r = c.get(reverse('contratos:indices_editar', args=[encode_id(idx.pk)]))
        assert r.status_code == 302
        msgs = ' '.join(str(m) for m in get_messages(r.wsgi_request))
        assert 'SEGREDO-B-002' not in msgs
        assert '1 contrato(s) de outras imobiliárias' in msgs

    def test_superusuario_ve_todos(self, cenario_indice):
        c = Client()
        c.force_login(SuperUserFactory())
        r = c.get(reverse('contratos:indices_retificar',
                          args=[encode_id(cenario_indice['idx'].pk)]))
        html = r.content.decode()
        assert 'SEGREDO-B-001' in html and 'PROPRIO-A-001' in html
        assert 'outras imobiliárias' not in html


# ─── Itens 2–4: intermediárias ───────────────────────────────────────────────

@pytest.fixture
def superuser_client():
    c = Client()
    c.force_login(SuperUserFactory())
    return c


def _inter(contrato, seq=1, valor='5000.00'):
    return PrestacaoIntermediaria.objects.create(
        contrato=contrato, numero_sequencial=seq, mes_vencimento=6, valor=Decimal(valor))


class TestFormaPagamentoIntermediaria:

    def _pagar(self, client, inter, **dados):
        payload = {'valor_pago': str(inter.valor), 'data_pagamento': date.today().isoformat()}
        payload.update(dados)
        return client.post(reverse('contratos:intermediarias_pagar', args=[encode_id(inter.pk)]),
                           json.dumps(payload), content_type='application/json')

    def test_sem_forma_retorna_400_sem_gravar(self, superuser_client):
        inter = _inter(ContratoFactory())
        r = self._pagar(superuser_client, inter)
        assert r.status_code == 400
        assert 'forma de pagamento' in r.json()['erro'].lower()
        inter.refresh_from_db()
        assert inter.paga is False
        assert not HistoricoPagamento.objects.exists()

    def test_forma_invalida_retorna_400(self, superuser_client):
        inter = _inter(ContratoFactory())
        r = self._pagar(superuser_client, inter, forma_pagamento='BITCOIN')
        assert r.status_code == 400
        inter.refresh_from_db()
        assert inter.paga is False

    def test_forma_informada_e_gravada(self, superuser_client):
        inter = _inter(ContratoFactory())
        r = self._pagar(superuser_client, inter, forma_pagamento='TRANSFERENCIA')
        assert r.status_code == 200, r.content
        assert HistoricoPagamento.objects.get().forma_pagamento == 'TRANSFERENCIA'

    def test_modal_oferece_formas_do_modelo_e_envia_campo(self, superuser_client):
        contrato = ContratoFactory()
        _inter(contrato)
        r = superuser_client.get(reverse('contratos:intermediarias_listar',
                                         args=[encode_id(contrato.pk)]))
        assert r.status_code == 200
        html = r.content.decode()
        assert 'id="pagarForma"' in html
        for valor, _ in HistoricoPagamento._meta.get_field('forma_pagamento').choices:
            assert f'value="{valor}"' in html
        assert 'forma_pagamento: forma' in html


class TestCapacidadeIntermediarias:

    def _criar(self, client, contrato, **dados):
        payload = {'mes_vencimento': 6, 'valor': '10.00'}
        payload.update(dados)
        return client.post(reverse('contratos:intermediarias_criar', args=[encode_id(contrato.pk)]),
                           json.dumps(payload), content_type='application/json')

    def test_ocorrencias_gigantes_rejeitadas_antes_de_montar_meses(self, superuser_client):
        contrato = ContratoFactory()
        r = self._criar(superuser_client, contrato, intervalo_meses=12, ocorrencias=10 ** 9)
        assert r.status_code == 400
        assert 'restando 30' in r.json()['erro']
        assert contrato.intermediarias.count() == 0

    def test_ocorrencias_acima_do_restante(self, superuser_client):
        contrato = ContratoFactory()
        for i in range(28):
            _inter(contrato, seq=i + 1, valor='10.00')
        r = self._criar(superuser_client, contrato, intervalo_meses=6, ocorrencias=3)
        assert r.status_code == 400
        assert 'restando 2' in r.json()['erro']
        assert contrato.intermediarias.count() == 28

    def test_ocorrencias_dentro_do_restante(self, superuser_client):
        contrato = ContratoFactory()
        for i in range(28):
            _inter(contrato, seq=i + 1, valor='10.00')
        r = self._criar(superuser_client, contrato, intervalo_meses=6, ocorrencias=2)
        assert r.status_code == 200, r.content
        assert contrato.intermediarias.count() == 30

    @pytest.mark.parametrize('intervalo', [-6, 'abc'])
    def test_intervalo_invalido(self, superuser_client, intervalo):
        contrato = ContratoFactory()
        r = self._criar(superuser_client, contrato, intervalo_meses=intervalo, ocorrencias=2)
        assert r.status_code == 400
        assert contrato.intermediarias.count() == 0


class TestTenantAtualizarExcluirIntermediaria:
    """Chama a view direto (sem o middleware de isolamento) para provar que a
    própria view verifica o tenant."""

    @pytest.fixture
    def cenario(self):
        user = UserFactory(is_staff=False, is_superuser=False)
        AcessoUsuarioFactory(usuario=user)
        inter_b = _inter(ContratoFactory())
        return user, inter_b

    def _req(self, user, body):
        req = RequestFactory().post('/x/', json.dumps(body), content_type='application/json')
        req.user = user
        return req

    def test_atualizar_de_outra_imobiliaria_negado(self, cenario):
        user, inter = cenario
        with pytest.raises(PermissionDenied):
            views.atualizar_intermediaria(self._req(user, {'valor': '1'}), encode_id(inter.pk))
        inter.refresh_from_db()
        assert inter.valor == Decimal('5000.00')

    def test_excluir_de_outra_imobiliaria_negado(self, cenario):
        user, inter = cenario
        with pytest.raises(PermissionDenied):
            views.excluir_intermediaria(self._req(user, {}), encode_id(inter.pk))
        assert PrestacaoIntermediaria.objects.filter(pk=inter.pk).exists()
