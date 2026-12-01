"""
Regras do motor de cobrança aplicadas na remessa, no retorno e no cadastro de
conta (tabela financeiro.services.bancos sincronizada com GET /api/bancos).
"""
import json

import pytest
from django.core.files.base import ContentFile
from django.test import Client

from tests.fixtures.factories import (
    ArquivoRetornoFactory, ContaBancariaFactory, ImobiliariaFactory, SuperUserFactory,
)

pytestmark = pytest.mark.django_db


def _admin():
    c = Client()
    c.force_login(SuperUserFactory())
    return c


class TestRemessa:

    def test_banco_fora_do_motor_nao_gera_remessa(self):
        from financeiro.services.cnab_service import CNABService
        conta = ContaBancariaFactory(banco='077', layout_cnab='CNAB_400')
        r = CNABService().gerar_remessa([], conta, layout='CNAB_400')
        assert r['sucesso'] is False
        assert 'não é atendido pelo motor' in r['erro']

    def test_layout_que_o_motor_nao_gera(self):
        from financeiro.services.cnab_service import CNABService
        conta = ContaBancariaFactory(banco='237', convenio='', layout_cnab='CNAB_240')
        r = CNABService().gerar_remessa([], conta, layout='CNAB_240')
        assert r['sucesso'] is False
        assert 'CNAB 400' in r['erro']


class TestRetorno:

    def test_arquivo_em_layout_que_o_motor_nao_le(self):
        from financeiro.models import StatusArquivoRetorno
        from financeiro.services.cnab_service import CNABService
        conta = ContaBancariaFactory(banco='001', layout_cnab='CNAB_400')
        linha240 = ('0' * 240 + '\n').encode('latin-1')
        retorno = ArquivoRetornoFactory(conta_bancaria=conta)
        retorno.arquivo.save('ret240.ret', ContentFile(linha240 * 3), save=True)
        r = CNABService().processar_retorno(retorno)
        assert r['sucesso'] is False
        assert 'CNAB 240' in r['erro'] and 'CNAB 400' in r['erro']
        retorno.refresh_from_db()
        assert retorno.status == StatusArquivoRetorno.ERRO


class TestCadastroConta:

    def _criar(self, c, imob, **dados):
        payload = {'imobiliaria_id': imob.pk, 'descricao': 'Conta', 'agencia': '1234',
                   'conta': '12345', 'convenio': '1234567', 'carteira': '18', **dados}
        return c.post('/api/contas/', json.dumps(payload), content_type='application/json')

    def test_layout_sem_retorno_e_recusado(self):
        c, imob = _admin(), ImobiliariaFactory()
        r = self._criar(c, imob, banco='001', layout_cnab='CNAB_240')
        assert r.status_code == 400
        assert 'layout_cnab' in r.json()['erros']

    def test_layout_omitido_usa_o_que_fecha_o_ciclo(self):
        from core.models import ContaBancaria
        c, imob = _admin(), ImobiliariaFactory()
        r = self._criar(c, imob, banco='001')
        assert r.status_code == 200, r.content
        assert ContaBancaria.objects.get(pk=r.json()['conta_id']).layout_cnab == 'CNAB_400'

    def test_banco_fora_do_motor_offline_e_recusado(self):
        c, imob = _admin(), ImobiliariaFactory()
        r = self._criar(c, imob, banco='260', carteira='1')
        assert r.status_code == 400
        assert 'banco' in r.json()['erros']

    def test_editar_outro_campo_de_conta_antiga_nao_trava(self):
        conta = ContaBancariaFactory(banco='001', layout_cnab='CNAB_240')   # combinação antiga
        r = _admin().post(f'/api/contas/{conta.pk}/atualizar/', json.dumps({'descricao': 'Nova'}),
                          content_type='application/json')
        assert r.status_code == 200, r.content

    def test_trocar_para_layout_sem_retorno_e_recusado(self):
        conta = ContaBancariaFactory(banco='001', layout_cnab='CNAB_400')
        r = _admin().post(f'/api/contas/{conta.pk}/atualizar/', json.dumps({'layout_cnab': 'CNAB_240'}),
                          content_type='application/json')
        assert r.status_code == 400
        conta.refresh_from_db()
        assert conta.layout_cnab == 'CNAB_400'
