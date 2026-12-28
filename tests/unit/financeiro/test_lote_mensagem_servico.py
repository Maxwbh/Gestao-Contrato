"""
Geração em lote: quando o serviço de boletos recusa o lote, a tela mostra um
motivo compreensível (ex.: endereço do serviço não encontrado) em vez de
"gerar_boletos_lote [banco]: HTTP 404: Not Found"; o detalhe técnico fica no log.
"""
from unittest import mock

import pytest

from financeiro.services.boleto_service import BoletoService, motivo_falha_servico_boletos


class TestMotivoFalhaServico:
    def test_404_orienta_a_conferir_o_endereco(self):
        m = motivo_falha_servico_boletos(404, 'Not Found')
        assert 'não encontrado no endereço configurado' in m
        assert 'BRCOBRANCA_URL' in m
        assert 'Not Found' not in m

    @pytest.mark.parametrize('status', [502, 503, 504])
    def test_indisponivel(self, status):
        assert 'indisponível no momento' in motivo_falha_servico_boletos(status)

    def test_erro_interno(self):
        assert 'Erro interno' in motivo_falha_servico_boletos(500)

    @pytest.mark.parametrize('status', [401, 403])
    def test_acesso_recusado(self, status):
        assert 'recusou o acesso' in motivo_falha_servico_boletos(status)

    def test_dados_recusados_mostra_o_motivo_da_api(self):
        m = motivo_falha_servico_boletos(422, 'CEP do pagador inválido')
        assert m.endswith('CEP do pagador inválido')

    def test_dados_recusados_sem_texto_longo(self):
        m = motivo_falha_servico_boletos(400, 'x' * 500)
        assert m == 'O serviço de boletos recusou os dados (HTTP 400).'


def test_lote_404_usa_o_motivo_por_parcela():
    parcela = mock.Mock(pk=11)
    conta = mock.Mock(pk=3, banco='756')
    resposta = mock.Mock(status_code=404, text='Not Found')
    svc = BoletoService(brcobranca_url='http://servico.invalido')
    with mock.patch.object(svc, '_get_banco_brcobranca', return_value='sicoob'), \
            mock.patch.object(svc, '_montar_dados_boleto', return_value=({}, '1')), \
            mock.patch.object(svc, '_extrair_mensagem_erro', return_value='Not Found'), \
            mock.patch('financeiro.services.boleto_service.requests.post', return_value=resposta):
        r = svc.gerar_boletos_lote([(parcela, conta)])
    assert r['gerados'] == 0
    assert 'não encontrado no endereço configurado' in r['erros_por_parcela'][11]
    # o texto técnico continua disponível para o log
    assert 'HTTP 404' in r['erros'][0]


def test_painel_agrupa_motivos_e_escapa_o_texto():
    from pathlib import Path
    html = Path('templates/financeiro/boletos/geracao_painel.html').read_text()
    assert 'const porMotivo = new Map();' in html
    assert "${esc(motivo)}" in html and "contratos.map(esc).join(', ')" in html
    assert "'Nenhum boleto foi gerado'" in html and "'alert-danger'" in html
