"""
HU-15 / D14 — Índices econômicos: cada operação exige a permissão Django
própria (view/add/change/delete_indicereajuste, importar_indice,
retificar_indice). Superusuário tem todas. Índice já utilizado em reajuste
aplicado não é alterado nem excluído pelo caminho comum; a retificação exige
permissão própria e grava o histórico (antes/depois, quem e quando).
"""
import importlib
import json
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import Permission
from django.urls import reverse

from contratos.models import IndiceReajuste, RetificacaoIndice
from core.hashids_utils import encode_id
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ReajusteFactory, SuperUserFactory, UserFactory,
)

VER = 'view_indicereajuste'
ADD = 'add_indicereajuste'
CHANGE = 'change_indicereajuste'
DELETE = 'delete_indicereajuste'
IMPORTAR = 'importar_indice'
RETIFICAR = 'retificar_indice'
TODAS = [VER, ADD, CHANGE, DELETE, IMPORTAR, RETIFICAR]


def _usuario_com(*codenames, **kwargs):
    user = UserFactory(**kwargs)
    perms = Permission.objects.filter(content_type__app_label='contratos', codename__in=codenames)
    assert perms.count() == len(codenames)
    user.user_permissions.add(*perms)
    return user


@pytest.fixture
def logar(client):
    def _logar(user):
        client.force_login(user)
        return client
    return _logar


@pytest.fixture
def indice(db):
    return IndiceReajuste.objects.create(
        tipo_indice='IPCA', ano=2026, mes=3, valor=Decimal('0.50'), fonte='IBGE',
    )


@pytest.fixture
def indice_usado(db):
    """IPCA 03/2026 dentro do período de referência de um reajuste aplicado."""
    idx = IndiceReajuste.objects.create(
        tipo_indice='IPCA', ano=2025, mes=6, valor=Decimal('0.26'), fonte='IBGE',
        numero_indice=Decimal('7100.0000'),
    )
    ReajusteFactory(
        indice_tipo='IPCA', aplicado=True, ciclo=2,
        periodo_referencia_inicio=date(2025, 1, 1),
        periodo_referencia_fim=date(2025, 12, 1),
    )
    return idx


def _hid(obj):
    return encode_id(obj.pk)


def _dados_indice(**extra):
    base = {'tipo_indice': 'IGPM', 'ano': 2026, 'mes': 4, 'valor': '0.30', 'fonte': 'Manual'}
    base.update(extra)
    return base


# ---------------------------------------------------------------------------
# Permissões por operação
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestConsultar:
    def test_sem_view_403(self, logar, indice):
        c = logar(UserFactory())
        assert c.get(reverse('contratos:indices_listar')).status_code == 403

    def test_com_view_lista_sem_acoes(self, logar, indice):
        c = logar(_usuario_com(VER))
        resp = c.get(reverse('contratos:indices_listar'))
        assert resp.status_code == 200
        assert resp.context['pode_alterar_indices'] is False
        html = resp.content.decode()
        assert reverse('contratos:indices_criar') not in html
        assert 'id="modalImportar"' not in html
        assert 'const PODE_ALTERAR_INDICES = false' in html
        assert 'const PODE_EXCLUIR_INDICES = false' in html
        assert 'const PODE_RETIFICAR_INDICES = false' in html

    def test_usuario_interno_novo_recebe_consulta(self, logar, indice):
        """Quem ganha acesso a imobiliária mantém a consulta que já tinha."""
        acesso = AcessoUsuarioFactory()
        assert acesso.usuario.has_perm('contratos.' + VER)
        assert not acesso.usuario.has_perm('contratos.' + ADD)
        resp = logar(acesso.usuario).get(reverse('contratos:indices_listar'))
        assert resp.status_code == 200
        assert resp.context['pode_alterar_indices'] is False


@pytest.mark.django_db
class TestCadastrar:
    def test_sem_add_403(self, logar):
        c = logar(_usuario_com(VER, CHANGE, DELETE, IMPORTAR))
        url = reverse('contratos:indices_criar')
        assert c.get(url).status_code == 403
        assert c.post(url, _dados_indice()).status_code == 403
        assert not IndiceReajuste.objects.filter(tipo_indice='IGPM').exists()

    def test_com_add_cria_e_ve_botao(self, logar):
        c = logar(_usuario_com(VER, ADD))
        html = c.get(reverse('contratos:indices_listar')).content.decode()
        assert reverse('contratos:indices_criar') in html
        assert 'id="modalImportar"' not in html      # importar é outra permissão
        resp = c.post(reverse('contratos:indices_criar'), _dados_indice())
        assert resp.status_code == 302
        assert IndiceReajuste.objects.filter(tipo_indice='IGPM').exists()


@pytest.mark.django_db
class TestAlterar:
    def test_sem_change_403(self, logar, indice):
        c = logar(_usuario_com(VER, ADD, DELETE))
        url = reverse('contratos:indices_editar', kwargs={'hid': _hid(indice)})
        resp = c.post(url, _dados_indice(tipo_indice='IPCA', mes=3, valor='9.99'))
        assert resp.status_code == 403
        indice.refresh_from_db()
        assert indice.valor == Decimal('0.50')

    def test_com_change_altera(self, logar, indice):
        c = logar(_usuario_com(VER, CHANGE))
        assert 'const PODE_ALTERAR_INDICES = true' in c.get(
            reverse('contratos:indices_listar')).content.decode()
        url = reverse('contratos:indices_editar', kwargs={'hid': _hid(indice)})
        resp = c.post(url, _dados_indice(tipo_indice='IPCA', ano=2026, mes=3, valor='0.55'))
        assert resp.status_code == 302
        indice.refresh_from_db()
        assert indice.valor == Decimal('0.5500')


@pytest.mark.django_db
class TestExcluir:
    def test_sem_delete_403(self, logar, indice):
        c = logar(_usuario_com(VER, CHANGE))
        url = reverse('contratos:indices_excluir', kwargs={'hid': _hid(indice)})
        assert c.post(url).status_code == 403
        assert IndiceReajuste.objects.filter(pk=indice.pk).exists()

    def test_com_delete_exclui(self, logar, indice):
        c = logar(_usuario_com(VER, DELETE))
        url = reverse('contratos:indices_excluir', kwargs={'hid': _hid(indice)})
        assert c.post(url).status_code == 302
        assert not IndiceReajuste.objects.filter(pk=indice.pk).exists()


@pytest.mark.django_db
class TestImportar:
    def _post(self, c):
        return c.post(reverse('contratos:indices_importar'),
                      data=json.dumps({'tipo_indice': 'IGPM', 'ano_inicio': 2026, 'mes_inicio': 4}),
                      content_type='application/json')

    @patch('contratos.views.requests.get')
    def test_sem_importar_403(self, mock_get, logar):
        c = logar(_usuario_com(VER, ADD, CHANGE, DELETE))
        resp = self._post(c)
        assert resp.status_code == 403
        assert resp.json()['success'] is False
        mock_get.assert_not_called()

    @patch('contratos.views.requests.get')
    def test_com_importar_importa_e_ve_botao(self, mock_get, logar):
        c = logar(_usuario_com(VER, IMPORTAR))
        html = c.get(reverse('contratos:indices_listar')).content.decode()
        assert 'id="modalImportar"' in html
        assert reverse('contratos:indices_criar') not in html   # cadastrar é outra
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: [{'data': '01/04/2026', 'valor': '0.30'}])
        resp = self._post(c)
        assert resp.status_code == 200
        assert resp.json()['created'] == 1


@pytest.mark.django_db
class TestSuperusuario:
    def test_superusuario_tem_tudo(self, logar, indice):
        su = SuperUserFactory()
        for cod in TODAS:
            assert su.has_perm('contratos.' + cod)
        resp = logar(su).get(reverse('contratos:indices_listar'))
        assert resp.context['pode_alterar_indices'] is True
        assert all(resp.context['perms_indices'].values())


@pytest.mark.django_db
class TestStaffSemPermissaoNaoGerencia:
    def test_staff_criado_depois_sem_permissao(self, logar, indice):
        """is_staff sozinho não dá mais acesso (a migração cobre quem já era
        staff; quem virar staff depois recebe as permissões explicitamente)."""
        c = logar(UserFactory(is_staff=True))
        assert c.get(reverse('contratos:indices_criar')).status_code == 403


# ---------------------------------------------------------------------------
# Migração: quem já era staff não perde acesso
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestMigracaoAtribuicao:
    def test_staff_existente_recebe_gestao_e_interno_recebe_consulta(self):
        mig = importlib.import_module('contratos.migrations.0018_indice_permissoes_retificacao')
        staff = UserFactory(is_staff=True)
        interno = AcessoUsuarioFactory().usuario
        interno.user_permissions.clear()          # simula usuário anterior ao signal
        comum = UserFactory()

        mig.atribuir_permissoes(django_apps, None)

        staff = type(staff).objects.get(pk=staff.pk)
        interno = type(interno).objects.get(pk=interno.pk)
        comum = type(comum).objects.get(pk=comum.pk)
        for cod in TODAS:
            assert staff.has_perm('contratos.' + cod), cod
        assert interno.has_perm('contratos.' + VER)
        assert not interno.has_perm('contratos.' + CHANGE)
        assert not comum.has_perm('contratos.' + VER)


# ---------------------------------------------------------------------------
# Índice já utilizado em reajuste
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestIndiceUtilizadoBloqueado:
    def test_identifica_uso_inclusive_mes_base(self, indice_usado):
        assert indice_usado.utilizado_em_reajuste
        # mês anterior ao início (base do número-índice) também conta
        base = IndiceReajuste.objects.create(tipo_indice='IPCA', ano=2024, mes=12, valor=Decimal('0.5'))
        assert base.utilizado_em_reajuste
        fora = IndiceReajuste.objects.create(tipo_indice='IPCA', ano=2026, mes=1, valor=Decimal('0.5'))
        assert not fora.utilizado_em_reajuste
        outro_tipo = IndiceReajuste.objects.create(tipo_indice='IGPM', ano=2025, mes=6, valor=Decimal('0.5'))
        assert not outro_tipo.utilizado_em_reajuste

    def test_reajuste_nao_aplicado_nao_bloqueia(self, db):
        idx = IndiceReajuste.objects.create(tipo_indice='INCC', ano=2025, mes=6, valor=Decimal('0.3'))
        ReajusteFactory(indice_tipo='INCC', aplicado=False,
                        periodo_referencia_inicio=date(2025, 1, 1),
                        periodo_referencia_fim=date(2025, 12, 1))
        assert not idx.utilizado_em_reajuste

    def test_alterar_bloqueado_com_mensagem(self, logar, indice_usado):
        c = logar(SuperUserFactory())
        url = reverse('contratos:indices_editar', kwargs={'hid': _hid(indice_usado)})
        resp = c.post(url, _dados_indice(tipo_indice='IPCA', ano=2025, mes=6, valor='9.99'), follow=True)
        indice_usado.refresh_from_db()
        assert indice_usado.valor == Decimal('0.2600')
        msgs = [str(m) for m in resp.context['messages']]
        assert any('já foi utilizado' in m and 'Retificar' in m for m in msgs)
        assert c.get(url).status_code == 302

    def test_alterar_bloqueado_sem_retificar_explica_permissao(self, logar, indice_usado):
        c = logar(_usuario_com(VER, CHANGE))
        url = reverse('contratos:indices_editar', kwargs={'hid': _hid(indice_usado)})
        resp = c.get(url, follow=True)
        msgs = [str(m) for m in resp.context['messages']]
        assert any('permissão de retificar' in m for m in msgs)

    def test_excluir_bloqueado_com_mensagem(self, logar, indice_usado):
        c = logar(SuperUserFactory())
        url = reverse('contratos:indices_excluir', kwargs={'hid': _hid(indice_usado)})
        resp = c.post(url, follow=True)
        assert IndiceReajuste.objects.filter(pk=indice_usado.pk).exists()
        msgs = [str(m) for m in resp.context['messages']]
        assert any('não pode ser excluído' in m for m in msgs)

    def test_lista_marca_em_uso(self, logar, indice_usado, indice):
        resp = logar(SuperUserFactory()).get(reverse('contratos:indices_listar'))
        assert resp.context['indices_utilizados'] == {indice_usado.pk}

    @patch('contratos.views.requests.get')
    def test_importacao_reporta_divergencia_de_indice_usado(self, mock_get, logar, db):
        idx = IndiceReajuste.objects.create(
            tipo_indice='IGPM', ano=2025, mes=6, valor=Decimal('0.2600'), fonte='BCB')
        ReajusteFactory(indice_tipo='IGPM', aplicado=True,
                        periodo_referencia_inicio=date(2025, 1, 1),
                        periodo_referencia_fim=date(2025, 12, 1))
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: [{'data': '01/06/2025', 'valor': '0.99'}])
        resp = logar(SuperUserFactory()).post(
            reverse('contratos:indices_importar'),
            data=json.dumps({'tipo_indice': 'IGPM', 'sobrescrever': True}),
            content_type='application/json')
        data = resp.json()
        assert data['success'] is True
        assert data['protegidos_divergentes'] == 1
        assert 'Retificar' in data['message']
        idx.refresh_from_db()
        assert idx.valor == Decimal('0.2600')


# ---------------------------------------------------------------------------
# Retificação
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestRetificacao:
    def _url(self, idx):
        return reverse('contratos:indices_retificar', kwargs={'hid': _hid(idx)})

    def _dados(self, **extra):
        base = {'valor': '0.31', 'numero_indice': '7105.0000', 'fonte': 'IBGE (republicado)',
                'motivo': 'IBGE republicou o índice de junho.'}
        base.update(extra)
        return base

    def test_sem_permissao_retificar_403(self, logar, indice_usado):
        c = logar(_usuario_com(VER, CHANGE, DELETE, ADD, IMPORTAR))
        assert c.get(self._url(indice_usado)).status_code == 403
        assert c.post(self._url(indice_usado), self._dados()).status_code == 403
        indice_usado.refresh_from_db()
        assert indice_usado.valor == Decimal('0.2600')
        assert not RetificacaoIndice.objects.exists()

    def test_retifica_e_registra_historico(self, logar, indice_usado):
        user = _usuario_com(VER, RETIFICAR)
        c = logar(user)
        resp = c.get(self._url(indice_usado))
        assert resp.status_code == 200
        # Total é global; o detalhe só aparece para a imobiliária do usuário
        # (este usuário não tem vínculo: o reajuste vira só contagem).
        assert resp.context['total_reajustes'] == 1
        assert (len(resp.context['reajustes'])
                + resp.context['reajustes_outras_imobiliarias']) == 1

        resp = c.post(self._url(indice_usado), self._dados(), follow=True)
        indice_usado.refresh_from_db()
        assert indice_usado.valor == Decimal('0.3100')
        assert indice_usado.numero_indice == Decimal('7105.0000')

        h = RetificacaoIndice.objects.get()
        assert h.indice == indice_usado
        assert (h.tipo_indice, h.ano, h.mes) == ('IPCA', 2025, 6)
        assert h.valor_anterior == Decimal('0.2600')
        assert h.valor_novo == Decimal('0.3100')
        assert h.dados_anteriores['numero_indice'] == '7100.0000'
        assert h.dados_novos['numero_indice'] == '7105.0000'
        assert h.usuario == user
        assert h.data is not None
        assert h.motivo == 'IBGE republicou o índice de junho.'
        assert 'ciclo 2' in h.reajustes_afetados

        msgs = [str(m) for m in resp.context['messages']]
        assert any('NÃO foram recalculadas' in m for m in msgs)

    def test_retificacao_nao_recalcula_parcelas(self, logar, indice_usado):
        from financeiro.models import Parcela, Reajuste
        reaj = Reajuste.objects.get()
        antes = list(Parcela.objects.filter(contrato=reaj.contrato)
                     .order_by('pk').values_list('valor_atual', flat=True))
        percentual_antes = reaj.percentual
        logar(_usuario_com(VER, RETIFICAR)).post(self._url(indice_usado), self._dados())
        reaj.refresh_from_db()
        assert reaj.percentual == percentual_antes
        depois = list(Parcela.objects.filter(contrato=reaj.contrato)
                      .order_by('pk').values_list('valor_atual', flat=True))
        assert antes == depois

    def test_motivo_obrigatorio(self, logar, indice_usado):
        c = logar(_usuario_com(VER, RETIFICAR))
        resp = c.post(self._url(indice_usado), self._dados(motivo='  '))
        assert resp.status_code == 200
        assert 'motivo' in resp.context['form'].errors
        indice_usado.refresh_from_db()
        assert indice_usado.valor == Decimal('0.2600')
        assert not RetificacaoIndice.objects.exists()

    def test_sem_mudanca_nao_registra(self, logar, indice_usado):
        c = logar(_usuario_com(VER, RETIFICAR))
        resp = c.post(self._url(indice_usado), {
            'valor': '0.26', 'numero_indice': '7100', 'fonte': 'IBGE', 'motivo': 'nada'})
        assert resp.status_code == 200
        assert not RetificacaoIndice.objects.exists()

    def test_indice_nao_utilizado_vai_para_edicao_comum(self, logar, indice):
        c = logar(_usuario_com(VER, RETIFICAR))
        resp = c.post(self._url(indice), self._dados())
        assert resp.status_code == 302
        indice.refresh_from_db()
        assert indice.valor == Decimal('0.5000')
        assert not RetificacaoIndice.objects.exists()

    def test_lista_mostra_retificar_para_quem_pode(self, logar, indice_usado):
        html = logar(_usuario_com(VER, RETIFICAR)).get(
            reverse('contratos:indices_listar')).content.decode()
        assert 'const PODE_RETIFICAR_INDICES = true' in html
        assert self._url(indice_usado) in html


@pytest.mark.django_db
class TestImportacaoAutomaticaProtegeIndiceUsado:
    def test_servico_nao_sobrescreve_indice_usado(self, indice_usado):
        from financeiro.services.indices_economicos_service import IndicesEconomicosService
        svc = IndicesEconomicosService()
        livre = IndiceReajuste.objects.create(
            tipo_indice='IPCA', ano=2026, mes=2, valor=Decimal('0.10'), fonte='IBGE')
        dados = [
            {'tipo_indice': 'IPCA', 'ano': 2025, 'mes': 6, 'valor': Decimal('0.99'), 'fonte': 'IBGE'},
            {'tipo_indice': 'IPCA', 'ano': 2026, 'mes': 2, 'valor': Decimal('0.20'), 'fonte': 'IBGE'},
        ]
        with patch.object(svc, 'buscar_indice', return_value=dados):
            res = svc.importar_indices('IPCA', date(2025, 6, 1), date(2026, 2, 1))
        indice_usado.refresh_from_db()
        livre.refresh_from_db()
        assert indice_usado.valor == Decimal('0.2600')
        assert livre.valor == Decimal('0.2000')
        assert any('já utilizado em reajuste' in m for m in res['mensagens_erro'])
