"""
Contrato do Cobrança_API 3.x (serviço de boletos e CNAB).

Validado contra o serviço real com dados fictícios. O que mudou em relação ao
BRCobrança e quebrava a emissão:
- campo fora do schema BoletoData responde 400 ("campo desconhecido em `data`");
- `type`, `include_data` e `template` do /api/boleto/multi vão na query;
- o lote é resiliente: o item que falha não cancela o lote e cada resultado
  traz `indice` — mapear pela posição atribuía o boleto ao vizinho;
- `template` fora de moderno/classico/carne responde 400 (o antigo 'prawn');
- convênio do BB com 8 dígitos responde 400;
- remessa: o motor não corta campo longo (o registro estoura e a remessa
  inteira é recusada) e o sequencial do Sicoob vai como número;
- retorno: a resposta é a lista de registros, a data vem como o banco
  escreveu (DDMMAA/DDMMAAAA) e `motivo_ocorrencia` é o rótulo da ocorrência
  (os códigos vêm em `motivos`).
"""
import base64
import json
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.base import ContentFile
from django.test import override_settings

from financeiro.models import ArquivoRetorno, ItemRetorno, StatusArquivoRetorno, StatusBoleto
from financeiro.services.boleto_service import (
    CAMPOS_BOLETO_API, BoletoService, campos_aceitos_boleto, template_boleto,
)
from financeiro.services.cnab_service import CNABService
from tests.fixtures.factories import (
    ContaBancariaFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory, ParcelaFactory,
)


def _pdf():
    return b'%PDF-1.4\n%%EOF\n'


# ---------------------------------------------------------------------------
# Campos e template
# ---------------------------------------------------------------------------

class TestCamposAceitos:
    def test_remove_campos_que_o_servico_recusa(self):
        dados = {
            'valor': 10.0, 'nosso_numero': '1', 'codigo_banco': '001',
            'documento_numero': 'X', 'especie': 'R$', 'codigo_multa': '2',
            'percentual_multa': 2.0, 'data_multa': '2027/01/01', 'codigo_mora': '2',
            'percentual_mora': 1.0, 'data_mora': '2027/01/01', 'desconto': 5.0,
            'data_desconto': '2027/01/01', 'emissao': '4', 'codigo_beneficiario': '1',
            'moeda': '9', 'bank': 'sicoob',
        }
        enviado = campos_aceitos_boleto(dados)
        assert set(enviado) == {'valor', 'nosso_numero', 'bank', 'numero_documento'}

    def test_numero_do_documento_pelo_nome_do_servico(self):
        """O alias do BRCobrança vira `numero_documento` (impresso na ficha)."""
        enviado = campos_aceitos_boleto({'documento_numero': 'CTR-1-001/012'})
        assert enviado == {'numero_documento': 'CTR-1-001/012'}

    def test_descarta_valor_nulo(self):
        assert campos_aceitos_boleto({'valor': 1.0, 'txid': None}) == {'valor': 1.0}

    @pytest.mark.parametrize('valor,esperado', [
        ('prawn', ''), ('', ''), ('moderno', 'moderno'), ('CLASSICO', 'classico'),
        ('carne', 'carne'),
    ])
    def test_template(self, valor, esperado):
        assert template_boleto(valor) == esperado

    def test_carne_nao_vale_no_boleto_avulso(self):
        assert template_boleto('carne', permitir_carne=False) == ''

    @override_settings(BRCOBRANCA_TEMPLATE='prawn')
    def test_template_legado_da_configuracao_e_ignorado(self):
        assert template_boleto() == ''


@pytest.mark.django_db
class TestMontagemDoBoleto:
    @pytest.mark.parametrize('banco,carteira,convenio', [
        ('001', '18', '1234567'), ('756', '1', '1234567'), ('104', '14', '123456'),
        ('341', '109', ''), ('237', '09', ''), ('033', '101', '1234567'),
    ])
    def test_so_campos_do_boletodata(self, banco, carteira, convenio):
        conta = ContaBancariaFactory(banco=banco, carteira=carteira, convenio=convenio)
        parcela = ParcelaFactory()
        dados, _ = BoletoService()._montar_dados_boleto(parcela, conta)
        fora = set(campos_aceitos_boleto(dados)) - CAMPOS_BOLETO_API
        assert not fora
        assert dados['external_id'] == f'P{parcela.pk}'

    def test_identificador_do_lote_unico_por_parcela(self):
        """Itaú: seu_numero repetia entre parcelas e o lote respondia 422."""
        conta = ContaBancariaFactory(banco='341', carteira='109', convenio='')
        svc = BoletoService()
        a, _ = svc._montar_dados_boleto(ParcelaFactory(), conta)
        b, _ = svc._montar_dados_boleto(ParcelaFactory(), conta)
        assert a['external_id'] != b['external_id']

    @pytest.mark.parametrize('convenio,esperado', [
        ('1234567', '1234567'), ('123456', '123456'), ('1234', '1234'),
        ('01234567', '1234567'),
    ])
    def test_convenio_bb_sem_completar_com_zeros(self, convenio, esperado):
        conta = ContaBancariaFactory(banco='001', carteira='18', convenio=convenio)
        dados, _ = BoletoService()._montar_dados_boleto(ParcelaFactory(), conta)
        assert dados['convenio'] == esperado

    def test_logo_empresa_e_texto_nao_caminho(self):
        conta = ContaBancariaFactory(banco='756', carteira='1', convenio='1234567')
        parcela = ParcelaFactory()
        imob = parcela.contrato.imovel.imobiliaria
        imob.logo = 'logos/marca.png'
        imob.save()
        dados, _ = BoletoService()._montar_dados_boleto(parcela, conta)
        assert dados['logo_empresa'] == (imob.nome or imob.razao_social)[:60]
        assert '/' not in dados['logo_empresa']


# ---------------------------------------------------------------------------
# Lote /api/boleto/multi
# ---------------------------------------------------------------------------

def _resposta_resiliente(falhar):
    """Resposta do Cobrança_API: só os válidos em `boletos`, falhas em `erros`."""
    chamadas = []

    def _post(url, files=None, data=None, params=None, headers=None, timeout=None):
        chamadas.append({'params': params, 'data': data})
        itens = json.loads(files['data'][1])
        boletos, erros = [], []
        for i, b in enumerate(itens):
            if i in falhar:
                erros.append({'item_id': b.get('external_id'), 'indice': i, 'bank': b['bank'],
                              'status': 'failed', 'errors': ['sacado_documento: CPF/CNPJ brasileiro inválido']})
            else:
                boletos.append({'item_id': b.get('external_id'), 'indice': i, 'bank': b['bank'],
                                'status': 'completed', 'nosso_numero': b['nosso_numero'].lstrip('0'),
                                'nosso_numero_formatado': f'NN{i}', 'nosso_numero_dv': str(i),
                                'linha_digitavel': f'LD{i}', 'codigo_barras': f'CB{i}'})
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            'status': 'partially_completed' if erros else 'completed',
            'total': len(itens), 'completed': len(boletos), 'failed': len(erros),
            'boletos': boletos, 'erros': erros,
            'content_base64': base64.b64encode(_pdf()).decode(),
        }
        return resp
    return _post, chamadas


@pytest.mark.django_db
class TestLoteResiliente:
    def _lote(self, falhar):
        conta = ContaBancariaFactory(banco='756', carteira='1', convenio='1234567')
        parcelas = [ParcelaFactory() for _ in range(3)]
        post, chamadas = _resposta_resiliente(falhar)
        with patch('financeiro.services.boleto_service.requests.post', side_effect=post):
            r = BoletoService().gerar_boletos_lote([(p, conta) for p in parcelas])
        for p in parcelas:
            p.refresh_from_db()
        return r, parcelas, chamadas

    def test_parametros_vao_na_query(self):
        _, _, chamadas = self._lote(set())
        assert chamadas[0]['params']['include_data'] == 'true'
        assert chamadas[0]['params']['type'] == 'pdf'
        assert not chamadas[0]['data']

    def test_falha_no_meio_nao_desloca_os_dados(self):
        r, (a, b, c), _ = self._lote({1})
        assert r['gerados'] == 2
        assert a.status_boleto == StatusBoleto.GERADO and a.linha_digitavel == 'LD0'
        assert b.status_boleto != StatusBoleto.GERADO
        assert c.status_boleto == StatusBoleto.GERADO and c.linha_digitavel == 'LD2'
        assert 'CPF/CNPJ' in r['erros_por_parcela'][b.pk]

    def test_lote_todo_recusado_mostra_o_motivo(self):
        conta = ContaBancariaFactory(banco='756', carteira='1', convenio='1234567')
        parcela = ParcelaFactory()
        resp = MagicMock()
        resp.status_code = 400
        resp.json.return_value = {
            'error': 'Boleto(s) com erros de validação',
            'validation_errors': [f'P{parcela.pk}: documento_cedente: CPF/CNPJ brasileiro inválido'],
        }
        with patch('financeiro.services.boleto_service.requests.post', return_value=resp):
            r = BoletoService().gerar_boletos_lote([(parcela, conta)])
        assert 'documento_cedente' in r['erros_por_parcela'][parcela.pk]


# ---------------------------------------------------------------------------
# Remessa
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestRemessa:
    def _payload(self, conta, layout):
        parcela = ParcelaFactory()
        type(parcela).objects.filter(pk=parcela.pk).update(
            status_boleto=StatusBoleto.GERADO, nosso_numero='00000029',
            conta_bancaria=conta, numero_documento='CTR-2023-0000-1000/012',
        )
        parcela.refresh_from_db()
        resp = MagicMock()
        resp.status_code = 200
        resp.content = b'REMESSA\n'
        resp.headers = {}
        with patch('financeiro.services.cnab_service.requests.post', return_value=resp) as post, \
                patch.object(CNABService, '_warm_up', return_value=True), \
                patch('financeiro.services.brcobranca_throttle.aguardar_cooldown_remessa'):
            CNABService().gerar_remessa([parcela], conta, layout=layout)
        _, kwargs = post.call_args
        return json.loads(kwargs['files']['data'][1].decode('utf-8'))

    def test_documento_cabe_no_cnab_400(self):
        conta = ContaBancariaFactory(banco='341', carteira='109', convenio='', layout_cnab='CNAB_400')
        payload = self._payload(conta, 'CNAB_400')
        assert len(payload['pagamentos'][0]['numero']) <= 10

    def test_agencia_e_dv_separados_no_cnab_240(self):
        """Juntos ('30731'), o BB gravava outra agência no header."""
        conta = ContaBancariaFactory(banco='001', carteira='18', convenio='1234567',
                                     agencia='3073-1', conta='1234567-0')
        payload = self._payload(conta, 'CNAB_240')
        assert payload['agencia'] == '3073'
        assert payload['digito_agencia'] == '1'

    def test_sicoob_sem_dv_da_agencia(self):
        conta = ContaBancariaFactory(banco='756', carteira='1', convenio='1234567', agencia='3073')
        payload = self._payload(conta, 'CNAB_240')
        assert 'digito_agencia' not in payload
        assert isinstance(payload['sequencial_remessa'], int)

    def test_mensagem_de_registro_estourado_orienta(self):
        resp = MagicMock()
        resp.status_code = 400
        resp.json.return_value = {'error': 'Erro ao gerar remessa',
                                  'validation_errors': ['registro 1 com 239 posições (esperado 240)']}
        msg = CNABService._mensagem_erro_remessa(resp, 'CNAB_240')
        assert 'dígitos verificadores' in msg


@pytest.mark.django_db
def test_sequencial_caixa_sem_prefixo_14():
    conta = ContaBancariaFactory(banco='104', carteira='14', convenio='123456')
    parcela = ParcelaFactory(conta_bancaria=conta, nosso_numero='14000000000000002-2',
                             nosso_numero_formatado='14000000000000002-2')
    assert parcela.get_nosso_numero_sequencial(conta) == '2'


# ---------------------------------------------------------------------------
# Retorno
# ---------------------------------------------------------------------------

def _boleto(conta, nosso_numero):
    imovel = ImovelFactory(imobiliaria=conta.imobiliaria)
    contrato = ContratoFactory(imovel=imovel, imobiliaria=conta.imobiliaria)
    parcela = contrato.parcelas.get(numero_parcela=1)
    type(parcela).objects.filter(pk=parcela.pk).update(
        status_boleto=StatusBoleto.GERADO, nosso_numero=nosso_numero,
        valor_boleto=parcela.valor_atual, conta_bancaria=conta,
    )
    parcela.refresh_from_db()
    return parcela


def _arquivo(conta):
    arq = ArquivoRetorno.objects.create(conta_bancaria=conta, nome_arquivo='CB0101.RET',
                                        status=StatusArquivoRetorno.PENDENTE)
    arq.arquivo.save('CB0101.RET', ContentFile(('0' + ' ' * 399).encode('latin-1')), save=True)
    return arq


@pytest.mark.django_db
class TestRetorno:
    def _processar(self, registros):
        conta = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(), banco='001')
        parcela = _boleto(conta, '00000012345678901')
        arq = _arquivo(conta)
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = registros
        with patch('financeiro.services.cnab_service.requests.post', return_value=resp):
            r = CNABService().processar_retorno(arq)
        return r, parcela, list(ItemRetorno.objects.filter(arquivo_retorno=arq))

    def test_resposta_em_lista_e_data_como_o_banco_escreveu(self):
        r, parcela, itens = self._processar([{
            'nosso_numero': '00000012345678901', 'codigo_ocorrencia': '06',
            'valor_titulo': 1500.0, 'valor_pago': 1500.0, 'data_ocorrencia': '150726',
            'data_credito': '16072026', 'motivo_ocorrencia': 'Liquidação normal',
        }])
        assert r['sucesso'] and r['total_registros'] == 1
        item = itens[0]
        assert item.parcela_id == parcela.pk
        assert item.data_ocorrencia.isoformat() == '2026-07-15'
        assert item.data_credito.isoformat() == '2026-07-16'
        # O rótulo da ocorrência não é código de motivo.
        assert item.motivo_ocorrencia == ''

    def test_motivos_em_lista(self):
        _, _, itens = self._processar([{
            'nosso_numero': '00000012345678901', 'codigo_ocorrencia': '03',
            'valor_titulo': 1500.0, 'data_ocorrencia': '150726',
            'motivo_ocorrencia': 'Entrada rejeitada', 'motivos': ['46', '48'],
        }])
        assert itens[0].motivo_ocorrencia == '46,48'
