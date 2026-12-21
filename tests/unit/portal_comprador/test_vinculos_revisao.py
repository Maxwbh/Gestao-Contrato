"""
Revisão do portal do comprador — vínculos D34 (item 13 e ajustes P2).

- 13a: "Cancelar pedido" não sobrescreve a decisão da imobiliária nem os
  contadores, e é recusado se a situação mudou.
- 13b: o intervalo entre envios vale por conta e cadastro, em todos os
  vínculos do par: cancelar e pedir de novo não o contorna.
- 13c: cadastro em várias imobiliárias — a aprovação do administrador de uma
  delas libera só os contratos dela.
- P2: motivo da recusa na tela, janela de 24 h das tentativas, auditoria na
  transação, admin do Django, documento alterado, pedido parado expira, código
  fora do console em produção, mensagem neutra e código colado com espaço.
"""
import re
from datetime import timedelta
from unittest import mock

import pytest
from django.contrib import admin
from django.core import mail
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import LogAuditoria
from portal_comprador import vinculos as svc
from portal_comprador.models import AcessoComprador, VinculoCadastroPortal as V
from tests.fixtures.factories import (
    CompradorFactory, ContratoFactory, ImobiliariaFactory, UserFactory,
)
from tests.unit.portal_comprador.test_d34_cpf_repetido import (  # noqa: F401 (fixtures)
    CPF, _emitir, _gestor, _limpa_cache, _token, cenario,
)

pytestmark = pytest.mark.django_db


def _codigo():
    return re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)


def _pedir(c, canal=V.CANAL_EMAIL):
    return svc.solicitar_codigo(c['acesso'], c['b'].pk, canal, c['acesso'].usuario)


def _pedir_imobiliaria(c):
    return svc.pedir_validacao_imobiliaria(c['acesso'], c['b'].pk, c['acesso'].usuario)


def _passar_intervalo(c, delta=timedelta(minutes=2)):
    V.objects.filter(acesso=c['acesso'], comprador=c['b']).update(
        ultimo_envio_em=timezone.now() - delta)


def _logs(acao, v=None):
    qs = LogAuditoria.objects.filter(acao=acao, entidade='VinculoCadastroPortal')
    return qs.filter(entidade_pk=v.pk) if v is not None else qs


def _revogar_post(client, v, situacao):
    dados = {} if situacao is None else {'situacao': situacao}
    return client.post(reverse('portal_comprador:revogar_vinculo', args=[v.pk]), dados)


def _superusuario():
    return UserFactory(is_superuser=True, is_staff=True)


# =============================================================================
# 13a — cancelar pedido
# =============================================================================

class TestCancelarPedido:
    def test_cancelar_depois_da_aprovacao_e_recusado(self, client, cenario):
        v = _pedir_imobiliaria(cenario)
        gestor = _gestor(cenario['beta'])
        svc.decidir(v, gestor, confirmar=True)
        # A tela do comprador ainda mostrava "pendente de validação".
        _revogar_post(client, v, V.STATUS_AGUARDANDO_IMOBILIARIA)
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO
        assert v.decidido_por == gestor and v.revogado_em is None
        assert not _logs('VINCULO_PORTAL_CANCELADO', v).exists()

    def test_sem_a_situacao_da_tela_nao_cancela(self, client, cenario):
        v = _pedir_imobiliaria(cenario)
        _revogar_post(client, v, None)
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_IMOBILIARIA

    def test_copia_antiga_nao_apaga_a_recusa(self, cenario):
        antigo = _pedir_imobiliaria(cenario)
        svc.decidir(V.objects.get(pk=antigo.pk), _gestor(cenario['beta']),
                    confirmar=False, motivo='Dados não conferem')
        with pytest.raises(svc.ErroVinculo, match='encerrado'):
            svc.revogar(antigo, cenario['acesso'].usuario, 'teste')
        antigo.refresh_from_db()
        assert antigo.status == V.STATUS_RECUSADO
        assert antigo.motivo_decisao == 'Dados não conferem'

    def test_copia_antiga_nao_zera_contadores(self, cenario):
        v = _pedir(cenario)
        antigo = V.objects.get(pk=v.pk)
        V.objects.filter(pk=v.pk).update(tentativas=3, envios_codigo=4)
        svc.revogar(antigo, cenario['acesso'].usuario, 'teste',
                    status_esperado=V.STATUS_AGUARDANDO_CODIGO)
        v.refresh_from_db()
        assert v.status == V.STATUS_REVOGADO
        assert (v.tentativas, v.envios_codigo) == (3, 4)

    def test_cancelar_com_a_situacao_certa(self, client, cenario):
        v = _pedir_imobiliaria(cenario)
        _revogar_post(client, v, V.STATUS_AGUARDANDO_IMOBILIARIA)
        v.refresh_from_db()
        assert v.status == V.STATUS_REVOGADO
        assert v.revogado_por == cenario['acesso'].usuario

    def test_tela_envia_a_situacao(self, client, cenario):
        _pedir_imobiliaria(cenario)
        html = client.get(reverse('portal_comprador:meus_cadastros')).content.decode()
        assert 'name="situacao" value="AGUARDANDO_IMOBILIARIA"' in html


# =============================================================================
# 13b — intervalo e limites por conta e cadastro
# =============================================================================

class TestIntervaloPorPar:
    def test_cancelar_e_pedir_de_novo_respeita_o_intervalo(self, cenario):
        v = _pedir(cenario)
        svc.revogar(v, cenario['acesso'].usuario, 'teste')
        with pytest.raises(svc.ErroVinculo, match='Aguarde'):
            _pedir(cenario)
        assert len(mail.outbox) == 1
        # Nenhum pedido novo foi aberto pelo envio negado.
        assert not V.objects.filter(status__in=V.STATUS_ATIVOS).exists()

    def test_cinco_codigos_em_segundos_nao_passam(self, cenario):
        for _ in range(svc.ENVIO_MAX_POR_VINCULO):
            try:
                v = _pedir(cenario)
                svc.revogar(v, cenario['acesso'].usuario, 'teste')
            except svc.ErroVinculo:
                pass
        assert len(mail.outbox) == 1

    def test_passado_o_intervalo_envia(self, cenario):
        v = _pedir(cenario)
        svc.revogar(v, cenario['acesso'].usuario, 'teste')
        _passar_intervalo(cenario)
        v2 = _pedir(cenario)
        assert v2.pk != v.pk and len(mail.outbox) == 2

    def test_limite_de_envios_continua_por_par(self, cenario):
        for _ in range(svc.ENVIO_MAX_POR_VINCULO):
            v = _pedir(cenario)
            svc.revogar(v, cenario['acesso'].usuario, 'teste')
            _passar_intervalo(cenario)
        with pytest.raises(svc.ErroVinculo, match='Limite de códigos'):
            _pedir(cenario)


# =============================================================================
# 13c — cadastro presente em várias imobiliárias
# =============================================================================

@pytest.fixture
def com_gama(cenario):
    gama = ImobiliariaFactory(nome='Imobiliaria Gama', contabilidade=cenario['alfa'].contabilidade)
    cg = ContratoFactory(comprador=cenario['b'], imovel__imobiliaria=gama,
                         numero_contrato='CTR-GAMA')
    pg = _emitir(cg.parcelas.order_by('numero_parcela').first())
    return dict(cenario, gama=gama, cg=cg, pg=pg)


def _contratos_do_portal(client):
    resp = client.get(reverse('portal_comprador:meus_contratos'))
    return {c.pk for c in resp.context['contratos']}


class TestEscopoDaAprovacao:
    def test_admin_da_beta_libera_so_a_beta(self, client, com_gama):
        c = com_gama
        v = _pedir_imobiliaria(c)
        svc.decidir(v, _gestor(c['beta']), confirmar=True)
        v.refresh_from_db()
        assert set(v.imobiliarias_aprovadas.values_list('pk', flat=True)) == {c['beta'].pk}
        assert _contratos_do_portal(client) == {c['ca'].pk, c['cb'].pk}
        # Rotas do contrato da Gama respondem como inexistentes.
        assert client.get(reverse('portal_comprador:detalhe_contrato',
                                  args=[c['cg'].pk])).status_code == 404
        assert client.get(reverse('portal_comprador:download_boleto',
                                  args=[c['pg'].pk])).status_code == 404
        assert client.get(reverse('portal_comprador:detalhe_contrato',
                                  args=[c['cb'].pk])).status_code == 200
        html = client.get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert 'CTR-GAMA' not in html and 'Imobiliaria Gama' not in html
        html = client.get(reverse('portal_comprador:meus_cadastros')).content.decode()
        assert 'Imobiliaria Beta' in html and 'Imobiliaria Gama' not in html
        log = _logs('VINCULO_PORTAL_APROVADO', v).get()
        assert log.dados['imobiliarias_liberadas'] == [c['beta'].pk]

    def test_aprovacao_da_gama_libera_so_a_gama(self, client, com_gama):
        c = com_gama
        v = _pedir_imobiliaria(c)
        svc.decidir(v, _gestor(c['gama']), confirmar=True)
        assert _contratos_do_portal(client) == {c['ca'].pk, c['cg'].pk}

    def test_intervencao_global_libera_o_cadastro_todo(self, client, com_gama):
        c = com_gama
        v = _pedir_imobiliaria(c)
        svc.decidir(v, _superusuario(), confirmar=True, motivo='Imobiliária sem administrador')
        assert _contratos_do_portal(client) == {c['ca'].pk, c['cb'].pk, c['cg'].pk}

    def test_codigo_ao_contato_do_cadastro_libera_o_cadastro_todo(self, client, com_gama):
        c = com_gama
        v = _pedir(c)
        svc.confirmar_codigo(v, _codigo())
        assert _contratos_do_portal(client) == {c['ca'].pk, c['cb'].pk, c['cg'].pk}

    def test_escopo_vazio_nao_libera_nada(self, client, com_gama):
        c = com_gama
        V.objects.create(acesso=c['acesso'], comprador=c['b'], status=V.STATUS_VERIFICADO,
                         metodo=V.METODO_IMOBILIARIA, verificado_em=timezone.now())
        assert _contratos_do_portal(client) == {c['ca'].pk}

    def test_gestao_mostra_para_quem_foi_liberado(self, client, com_gama):
        c = com_gama
        v = _pedir_imobiliaria(c)
        gestor = _gestor(c['beta'])
        svc.decidir(v, gestor, confirmar=True)
        client.force_login(gestor)
        html = client.get(reverse('portal_gestao:vinculos'), {'situacao': 'todos'}).content.decode()
        assert 'Contratos liberados: Imobiliaria Beta' in html
        assert 'Imobiliaria Gama' not in html


# =============================================================================
# P2
# =============================================================================

class TestMotivoDaRecusa:
    def test_comprador_ve_o_motivo_da_recusa(self, client, cenario):
        v = _pedir_imobiliaria(cenario)
        svc.decidir(v, _gestor(cenario['beta']), confirmar=False,
                    motivo='Documento não confere com o contrato')
        html = client.get(reverse('portal_comprador:meus_cadastros')).content.decode()
        assert 'Motivo: Documento não confere com o contrato' in html


class TestJanelaDasTentativas:
    """Tentativas podem ocorrer até a validade do código depois do envio."""

    def _antigo(self, c, atras):
        return V.objects.create(
            acesso=c['acesso'], comprador=c['b'], status=V.STATUS_REVOGADO,
            tentativas=svc.CODIGO_MAX_TENTATIVAS, envios_codigo=1,
            ultimo_envio_em=timezone.now() - atras, revogado_em=timezone.now())

    def test_tentativas_feitas_ha_menos_de_24h_contam(self, cenario):
        # Envio há 24 h e 5 min; as tentativas podem ter sido até 10 min depois.
        self._antigo(cenario, svc.JANELA_LIMITES + timedelta(minutes=5))
        with pytest.raises(svc.ErroVinculo, match='Tentativas esgotadas'):
            _pedir(cenario)
        _, falhas = svc._uso_do_par(cenario['acesso'].pk, cenario['b'].pk, timezone.now())
        assert falhas == svc.CODIGO_MAX_TENTATIVAS

    def test_depois_da_janela_mais_a_validade_libera(self, cenario):
        self._antigo(cenario, svc.JANELA_LIMITES + svc.CODIGO_VALIDADE + timedelta(minutes=1))
        _pedir(cenario)
        assert len(mail.outbox) == 1

    def test_envios_seguem_a_janela_de_24h(self, cenario):
        v = self._antigo(cenario, svc.JANELA_LIMITES + timedelta(minutes=5))
        V.objects.filter(pk=v.pk).update(tentativas=0, envios_codigo=svc.ENVIO_MAX_POR_VINCULO)
        envios, _ = svc._uso_do_par(cenario['acesso'].pk, cenario['b'].pk, timezone.now())
        assert envios == 0


class TestAuditoria:
    def test_eventos_do_portal_com_a_imobiliaria_responsavel(self, client, cenario):
        resp = client.post(reverse('portal_comprador:solicitar_vinculo'), {
            'cadastro': _token(cenario['acesso'], cenario['b'].pk), 'canal': 'EMAIL'})
        assert resp.status_code == 302
        v = V.objects.get(comprador=cenario['b'])
        client.post(reverse('portal_comprador:confirmar_vinculo', args=[v.pk]),
                    {'codigo': _codigo()})
        _revogar_post(client, v, V.STATUS_VERIFICADO)
        for acao in ('VINCULO_PORTAL_SOLICITADO', 'VINCULO_PORTAL_CODIGO_ENVIADO',
                     'VINCULO_PORTAL_CONFIRMADO', 'VINCULO_PORTAL_CANCELADO'):
            log = _logs(acao, v).get()
            assert log.usuario == cenario['acesso'].usuario, acao
            assert log.dados['imobiliaria_id'] == cenario['beta'].pk, acao
            assert log.dados['imobiliarias_responsaveis'] == [cenario['beta'].pk], acao
            assert log.ip_address, acao
        # O código nunca vai para o registro.
        codigo = re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)
        for log in _logs('VINCULO_PORTAL_CODIGO_ENVIADO', v):
            assert codigo not in str(log.dados) and codigo not in log.descricao

    def test_pedido_a_imobiliaria_e_decisao_auditados(self, cenario):
        v = _pedir_imobiliaria(cenario)
        assert _logs('VINCULO_PORTAL_SOLICITADO', v).exists()
        svc.decidir(v, _gestor(cenario['beta']), confirmar=True)
        log = _logs('VINCULO_PORTAL_APROVADO', v).get()
        assert log.dados['imobiliaria_id'] == cenario['beta'].pk

    @pytest.mark.parametrize('acao', ['cancelar', 'decidir', 'revogar_gestao', 'confirmar'])
    def test_falha_no_registro_desfaz_a_mudanca(self, cenario, acao):
        if acao == 'confirmar':
            v = _pedir(cenario)
            codigo = _codigo()
        elif acao == 'revogar_gestao':
            v = _pedir_imobiliaria(cenario)
            svc.decidir(v, _gestor(cenario['beta']), confirmar=True)
        else:
            v = _pedir_imobiliaria(cenario)
        v.refresh_from_db()
        antes = v.status
        gestor = _gestor(cenario['beta'])
        with mock.patch.object(LogAuditoria.objects, 'create', side_effect=RuntimeError('falhou')):
            with pytest.raises(RuntimeError):
                if acao == 'cancelar':
                    svc.revogar(v, cenario['acesso'].usuario, 'teste')
                elif acao == 'decidir':
                    svc.decidir(v, gestor, confirmar=True)
                elif acao == 'revogar_gestao':
                    svc.revogar_pela_gestao(v, gestor, 'motivo')
                else:
                    svc.confirmar_codigo(v, codigo)
        v.refresh_from_db()
        assert v.status == antes
        assert not v.imobiliarias_aprovadas.exists() or acao == 'revogar_gestao'


class TestAdminDjango:
    def _req(self):
        req = RequestFactory().get('/')
        req.user = _superusuario()
        return req

    def test_vinculo_nao_pode_ser_apagado(self, cenario):
        modelo_admin = admin.site._registry[V]
        v = _pedir_imobiliaria(cenario)
        req = self._req()
        assert modelo_admin.has_delete_permission(req) is False
        assert modelo_admin.has_delete_permission(req, v) is False
        assert 'delete_selected' not in modelo_admin.get_actions(req)
        for campo in ('acesso', 'comprador'):
            assert campo in modelo_admin.get_readonly_fields(req, v)

    def test_conta_nao_troca_de_cadastro(self, cenario):
        modelo_admin = admin.site._registry[AcessoComprador]
        req = self._req()
        campos = modelo_admin.get_readonly_fields(req, cenario['acesso'])
        assert 'comprador' in campos and 'usuario' in campos
        # Na criação, os campos continuam editáveis.
        campos = modelo_admin.get_readonly_fields(req, None)
        assert 'comprador' not in campos


class TestDocumentoAlterado:
    def test_documento_guardado_na_verificacao(self, cenario):
        v = _pedir(cenario)
        svc.confirmar_codigo(v, _codigo())
        v.refresh_from_db()
        assert v.documento_verificado == re.sub(r'\D', '', CPF)

    def test_cpf_trocado_nos_dois_cadastros_nao_vale(self, client, cenario):
        v = _pedir(cenario)
        svc.confirmar_codigo(v, _codigo())
        novo = '999.888.777-66'
        for k in ('a', 'b'):
            cenario[k].cpf = novo
            cenario[k].save()
        # A conta e o cadastro continuam com o mesmo CPF, mas não o da verificação.
        assert svc.cadastros_da_conta(cenario['acesso']) == [cenario['a'].pk]
        assert client.get(reverse('portal_comprador:detalhe_contrato',
                                  args=[cenario['cb'].pk])).status_code == 404

    def test_tela_nao_mostra_verificado_quando_o_cpf_mudou(self, client, cenario):
        v = _pedir(cenario)
        svc.confirmar_codigo(v, _codigo())
        cenario['b'].cpf = '999.888.777-66'
        cenario['b'].save()
        html = client.get(reverse('portal_comprador:meus_cadastros')).content.decode()
        assert 'Suspenso' in html
        assert '>Verificado<' not in html
        assert 'Imobiliaria Beta' not in html

    def test_vinculo_antigo_sem_documento_guardado_compara_com_a_conta(self, cenario):
        V.objects.create(acesso=cenario['acesso'], comprador=cenario['b'],
                         status=V.STATUS_VERIFICADO, metodo=V.METODO_CODIGO_EMAIL,
                         verificado_em=timezone.now())
        assert set(svc.cadastros_da_conta(cenario['acesso'])) == {cenario['a'].pk, cenario['b'].pk}
        cenario['b'].cpf = '999.888.777-66'
        cenario['b'].save()
        assert svc.cadastros_da_conta(cenario['acesso']) == [cenario['a'].pk]


class TestPedidoParadoExpira:
    def _parado(self, c, atras=timedelta(minutes=11)):
        v = _pedir(c)
        V.objects.filter(pk=v.pk).update(
            ultimo_envio_em=timezone.now() - atras,
            codigo_expira_em=timezone.now() - atras + svc.CODIGO_VALIDADE)
        return v

    def test_expira_na_leitura(self, client, cenario):
        v = self._parado(cenario)
        html = client.get(reverse('portal_comprador:meus_cadastros')).content.decode()
        v.refresh_from_db()
        assert v.status == V.STATUS_REVOGADO and v.expirado
        assert v.revogado_por is None
        assert 'Pedido expirado' in html
        assert _logs('VINCULO_PORTAL_EXPIRADO', v).count() == 1

    def test_codigo_ainda_valido_nao_expira(self, client, cenario):
        v = self._parado(cenario, atras=timedelta(minutes=5))
        client.get(reverse('portal_comprador:meus_cadastros'))
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_CODIGO

    def test_pedido_parado_nao_segura_o_cadastro(self, cenario):
        v = self._parado(cenario)
        # Outra conta com o mesmo CPF (outro cadastro) pode pedir o vínculo.
        c = CompradorFactory(cpf=CPF, email='joao.c@exemplo.com')
        outra = AcessoComprador.objects.create(email_verificado=True, comprador=c, usuario=UserFactory())
        assert cenario['b'] in svc.candidatos(outra)
        v.refresh_from_db()
        assert v.status == V.STATUS_REVOGADO

    def test_contadores_do_pedido_expirado_continuam_valendo(self, cenario):
        v = self._parado(cenario)
        V.objects.filter(pk=v.pk).update(tentativas=svc.CODIGO_MAX_TENTATIVAS)
        with pytest.raises(svc.ErroVinculo, match='Tentativas esgotadas'):
            _pedir(cenario)
        v.refresh_from_db()
        assert v.expirado


class TestCodigoForaDoConsole:
    _CONSOLE = dict(
        EMAIL_BACKEND='notificacoes.email_backend.ModoTesteEmailBackend',
        EMAIL_BACKEND_REAL='django.core.mail.backends.console.EmailBackend',
    )

    def test_producao_sem_servidor_de_email_nao_gera_codigo(self, cenario, capsys):
        with override_settings(DEBUG=False, TEST_MODE=False, **self._CONSOLE):
            with pytest.raises(svc.ErroVinculo) as exc:
                _pedir(cenario)
        assert str(exc.value) == svc.MSG_ENVIO_INDISPONIVEL
        assert 'Subject:' not in capsys.readouterr().out  # nada no console
        # Nada foi gerado nem contado.
        assert not V.objects.filter(envios_codigo__gt=0).exists()

    def test_modo_de_teste_pode_usar_o_console(self, cenario, capsys):
        with override_settings(DEBUG=False, TEST_MODE=True,
                               TEST_RECIPIENT_EMAIL='teste@exemplo.com', **self._CONSOLE):
            _pedir(cenario)
        assert 'Subject:' in capsys.readouterr().out  # mensagem escrita no console

    def test_debug_pode_usar_o_console(self, cenario, capsys):
        with override_settings(DEBUG=True, TEST_MODE=False, **self._CONSOLE):
            _pedir(cenario)
        assert 'Subject:' in capsys.readouterr().out  # mensagem escrita no console

    def test_whatsapp_nao_depende_do_email(self, cenario, monkeypatch):
        from notificacoes import services
        enviados = []
        monkeypatch.setattr(services.ServicoWhatsApp, 'enviar',
                            staticmethod(lambda dest, msg: enviados.append(msg) or True))
        with override_settings(DEBUG=False, TEST_MODE=False, **self._CONSOLE):
            _pedir(cenario, canal=V.CANAL_WHATSAPP)
        assert len(enviados) == 1

    def test_codigo_nao_vai_para_o_log(self, cenario, caplog):
        caplog.set_level('DEBUG')
        _pedir(cenario)
        assert _codigo() not in caplog.text


class TestMensagemNeutra:
    @override_settings(TEST_MODE=True, TEST_RECIPIENT_EMAIL='')
    def test_modo_de_teste_sem_destinatario(self, client, cenario):
        resp = client.post(reverse('portal_comprador:solicitar_vinculo'), {
            'cadastro': _token(cenario['acesso'], cenario['b'].pk), 'canal': 'EMAIL'},
            follow=True)
        textos = [str(m) for m in resp.context['messages']]
        assert svc.MSG_ENVIO_INDISPONIVEL in textos
        assert not any('teste' in t.lower() for t in textos)
        v = V.objects.get(comprador=cenario['b'])
        assert v.codigo_hash == ''
        assert _logs('VINCULO_PORTAL_CODIGO_NAO_ENVIADO', v).exists()


class TestCodigoColado:
    @pytest.mark.parametrize('colado', ['{a} {b}', ' {a}-{b} ', '{a}.{b}'])
    def test_codigo_com_espaco_ou_separador_vale(self, client, cenario, colado):
        v = _pedir(cenario)
        codigo = _codigo()
        client.post(reverse('portal_comprador:confirmar_vinculo', args=[v.pk]),
                    {'codigo': colado.format(a=codigo[:3], b=codigo[3:])})
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO

    def test_campo_nao_corta_o_texto_colado(self, client, cenario):
        _pedir(cenario)
        html = client.get(reverse('portal_comprador:meus_cadastros')).content.decode()
        campo = re.search(r'<input[^>]*name="codigo"[^>]*>', html).group(0)
        assert 'maxlength="6"' not in campo and 'pattern=' not in campo
        assert 'data-codigo-vinculo' in campo
        assert "replace(/\\D/g, '')" in html

    def test_normalizar_codigo(self):
        assert svc.normalizar_codigo('123 456') == '123456'
        assert svc.normalizar_codigo(None) == ''


class TestMigracaoDoEscopo:
    def test_aprovacoes_existentes_ficam_no_escopo_do_aprovador(self, com_gama):
        import importlib
        from django.apps import apps
        mig = importlib.import_module(
            'portal_comprador.migrations.0007_vinculo_escopo_e_documento')
        c = com_gama
        gestor = _gestor(c['beta'])
        local = V.objects.create(acesso=c['acesso'], comprador=c['b'], status=V.STATUS_VERIFICADO,
                                 metodo=V.METODO_IMOBILIARIA, decidido_por=gestor,
                                 verificado_em=timezone.now())
        mig._escopo_das_aprovacoes_existentes(apps, None)
        assert set(local.imobiliarias_aprovadas.values_list('pk', flat=True)) == {c['beta'].pk}
        local.status = V.STATUS_REVOGADO
        local.save()
        sem_aprovador = V.objects.create(
            acesso=c['acesso'], comprador=c['b'], status=V.STATUS_VERIFICADO,
            metodo=V.METODO_IMOBILIARIA, verificado_em=timezone.now())
        mig._escopo_das_aprovacoes_existentes(apps, None)
        assert not sem_aprovador.imobiliarias_aprovadas.exists()
