"""
Revisão final — D34: os limites do código de verificação valem por par
(conta do portal, cadastro) numa janela, somando todos os vínculos do par.
Revogar o pedido pendente e pedir de novo, ou pedir um código novo, não
devolve envios nem tentativas.
"""
import re
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from portal_comprador import vinculos as svc
from portal_comprador.models import VinculoCadastroPortal as V
from tests.unit.portal_comprador.test_d34_cpf_repetido import (  # noqa: F401 (fixtures)
    _limpa_cache, cenario,
)

pytestmark = pytest.mark.django_db


def _codigo():
    return re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)


def _errado(codigo):
    return '000000' if codigo != '000000' else '111111'


def _passar_intervalo(c, delta=timedelta(minutes=2)):
    V.objects.filter(acesso=c['acesso'], comprador=c['b']).update(
        ultimo_envio_em=timezone.now() - delta)


def _pedir(c):
    return svc.solicitar_codigo(c['acesso'], c['b'].pk, V.CANAL_EMAIL, c['acesso'].usuario)


def _revogar_aberto(c):
    v = V.objects.filter(acesso=c['acesso'], comprador=c['b'],
                         status__in=V.STATUS_ATIVOS).first()
    if v:
        svc.revogar(v, c['acesso'].usuario, 'teste')


class TestLimitesPorPar:
    def test_revogar_e_pedir_de_novo_nao_zera_os_envios(self, cenario):
        for _ in range(svc.ENVIO_MAX_POR_VINCULO * 3):
            try:
                _pedir(cenario)
            except svc.ErroVinculo:
                pass
            _revogar_aberto(cenario)
            _passar_intervalo(cenario)
        assert len(mail.outbox) == svc.ENVIO_MAX_POR_VINCULO
        assert V.objects.filter(acesso=cenario['acesso'], comprador=cenario['b']).count() > 1
        with pytest.raises(svc.ErroVinculo, match='Limite de códigos'):
            _pedir(cenario)

    def test_revogar_e_pedir_de_novo_nao_devolve_tentativas(self, cenario):
        falhas = 0
        rodadas = 0
        while rodadas < 10:
            rodadas += 1
            try:
                v = _pedir(cenario)
            except svc.ErroVinculo as e:
                assert 'Tentativas esgotadas' in str(e)
                break
            codigo = _codigo()
            for _ in range(2):
                with pytest.raises(svc.ErroVinculo):
                    svc.confirmar_codigo(v, _errado(codigo))
                falhas += 1
            _revogar_aberto(cenario)
            _passar_intervalo(cenario)
        # no máximo CODIGO_MAX_TENTATIVAS palpites contaram no total
        total = sum(V.objects.filter(acesso=cenario['acesso'], comprador=cenario['b'])
                    .values_list('tentativas', flat=True))
        assert total <= svc.CODIGO_MAX_TENTATIVAS
        assert rodadas < 10  # o laço foi bloqueado
        assert not V.objects.filter(status=V.STATUS_VERIFICADO).exists()

    def test_novo_codigo_nao_zera_as_tentativas(self, cenario):
        v = _pedir(cenario)
        codigo = _codigo()
        for _ in range(svc.CODIGO_MAX_TENTATIVAS - 1):
            with pytest.raises(svc.ErroVinculo):
                svc.confirmar_codigo(v, _errado(codigo))
        _passar_intervalo(cenario)
        v = _pedir(cenario)
        codigo = _codigo()
        with pytest.raises(svc.ErroVinculo, match='Tentativas esgotadas'):
            svc.confirmar_codigo(v, _errado(codigo))
        # o código certo já não vale
        with pytest.raises(svc.ErroVinculo):
            svc.confirmar_codigo(v, codigo)
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_CODIGO and v.codigo_hash == ''
        _passar_intervalo(cenario)
        with pytest.raises(svc.ErroVinculo, match='Tentativas esgotadas'):
            _pedir(cenario)

    def test_tentativas_de_vinculo_revogado_contam_na_confirmacao(self, cenario):
        v = _pedir(cenario)
        codigo = _codigo()
        for _ in range(svc.CODIGO_MAX_TENTATIVAS - 1):
            with pytest.raises(svc.ErroVinculo):
                svc.confirmar_codigo(v, _errado(codigo))
        _revogar_aberto(cenario)
        _passar_intervalo(cenario)
        v2 = _pedir(cenario)
        assert v2.pk != v.pk
        with pytest.raises(svc.ErroVinculo, match='esgotadas'):
            svc.confirmar_codigo(v2, _errado(_codigo()))

    def test_codigo_certo_dentro_do_limite_verifica(self, cenario):
        v = _pedir(cenario)
        codigo = _codigo()
        with pytest.raises(svc.ErroVinculo, match='Restam'):
            svc.confirmar_codigo(v, _errado(codigo))
        _revogar_aberto(cenario)
        _passar_intervalo(cenario)
        v = _pedir(cenario)
        assert svc.confirmar_codigo(v, _codigo()) is True

    def test_janela_vencida_libera_novos_pedidos(self, cenario):
        for _ in range(svc.ENVIO_MAX_POR_VINCULO):
            _pedir(cenario)
            _revogar_aberto(cenario)
            _passar_intervalo(cenario)
        with pytest.raises(svc.ErroVinculo):
            _pedir(cenario)
        _passar_intervalo(cenario, svc.JANELA_LIMITES + timedelta(hours=1))
        _pedir(cenario)
        assert len(mail.outbox) == svc.ENVIO_MAX_POR_VINCULO + 1
