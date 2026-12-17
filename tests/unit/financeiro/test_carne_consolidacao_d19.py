"""
D19 (HU-07) — consolidação do carnê com pypdf, reutilizando os boletos emitidos.

| Cenário                    | Resultado esperado                              |
|----------------------------|-------------------------------------------------|
| Um boleto registrado       | Entrega o PDF existente                         |
| Vários boletos registrados | Consolida em um único PDF                       |
| Biblioteca indisponível    | Informa a indisponibilidade e oferece o ZIP     |
| PDF inválido               | Identifica a parcela (número e contrato)        |
| Falha na consolidação      | Nenhuma nova cobrança registrada                |
| Nova tentativa             | Reutiliza os boletos existentes                 |

Critério essencial: uma falha na montagem do carnê jamais provoca nova cobrança.
"""
import io
import json
import sys
import zipfile
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from pypdf import PdfReader

from financeiro.models import Parcela, StatusBoleto, StatusCobranca
from financeiro.services.carne_service import (
    CarneIndisponivel, ConsolidacaoIndisponivel, PdfInvalidoParcela,
    gerar_carne_multiplos_contratos, gerar_carne_pdf,
)
from tests.fixtures.factories import (
    ContaBancariaApiFactory, ContaBancariaFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory,
)
from tests.fixtures.pdf import pdf_minimo

pytestmark = pytest.mark.django_db

CLIENT = 'financeiro.services.boleto_api_client.BoletoApiClient'
PDF_QUEBRADO = b'%PDF-1.4 conteudo truncado sem xref'


def _textos(pdf):
    return [pg.extract_text().strip() for pg in PdfReader(io.BytesIO(pdf)).pages]


def _sem_pypdf(monkeypatch):
    """Simula a biblioteca ausente: `import pypdf` levanta ImportError."""
    monkeypatch.setitem(sys.modules, 'pypdf', None)


def _registrar(parcela, conta, n, pdf):
    parcela.conta_bancaria = conta
    parcela.nosso_numero = f'N{n}'
    parcela.cobranca_id = f'K{n}'
    parcela.status_boleto = StatusBoleto.REGISTRADO
    parcela.status_cobranca = StatusCobranca.REGISTRADA
    parcela.provider = conta.provider
    parcela.valor_boleto = parcela.valor_atual
    parcela.boleto_pdf_db = pdf
    parcela.save()
    return parcela


@pytest.fixture
def cenario_api(db):
    imob = ImobiliariaFactory()
    conta = ContaBancariaApiFactory(imobiliaria=imob, principal=True)
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob))
    parcelas = list(contrato.parcelas.order_by('numero_parcela')[:3])
    return conta, contrato, parcelas


@pytest.fixture
def staff_cli(db):
    u = get_user_model().objects.create_user('d19_staff', password='x', is_staff=True, is_superuser=True)
    c = Client()
    c.force_login(u)
    return c


def _post_carne(cli, contrato, parcelas, **extra):
    return cli.post(
        reverse('financeiro:download_carne_pdf', kwargs={'contrato_id': contrato.pk}),
        content_type='application/json',
        data=json.dumps({'parcela_ids': [p.pk for p in parcelas], **extra}),
    )


class TestConsolidacaoRegistrados:
    def test_um_boleto_registrado_entrega_o_pdf_existente(self, cenario_api):
        conta, contrato, (p1, _, _) = cenario_api
        pdf = pdf_minimo('parcela 1')
        _registrar(p1, conta, 1, pdf)
        with patch(f'{CLIENT}.gerar_carne') as reg_carne, \
                patch(f'{CLIENT}.registrar_cobranca') as reg:
            assert gerar_carne_pdf([p1], contrato) == pdf
        assert not reg_carne.called and not reg.called

    def test_um_boleto_registrado_sem_pypdf_ainda_entrega_o_pdf(self, cenario_api, monkeypatch):
        conta, contrato, (p1, _, _) = cenario_api
        pdf = pdf_minimo('parcela 1')
        _registrar(p1, conta, 1, pdf)
        _sem_pypdf(monkeypatch)
        assert gerar_carne_pdf([p1], contrato) == pdf

    def test_varios_registrados_consolida_em_um_unico_pdf(self, cenario_api):
        conta, contrato, parcelas = cenario_api
        for i, p in enumerate(parcelas, start=1):
            _registrar(p, conta, i, pdf_minimo(f'parcela {i}'))
        with patch(f'{CLIENT}.gerar_carne') as reg_carne, \
                patch(f'{CLIENT}.registrar_cobranca') as reg:
            resultado = gerar_carne_pdf(parcelas, contrato)
        assert _textos(resultado) == ['parcela 1', 'parcela 2', 'parcela 3']
        assert not reg_carne.called and not reg.called


class TestFalhaSemNovaCobranca:
    def test_biblioteca_indisponivel_informa_e_nao_registra(self, cenario_api, monkeypatch):
        conta, contrato, (p1, p2, p3) = cenario_api
        _registrar(p1, conta, 1, pdf_minimo('parcela 1'))
        _registrar(p2, conta, 2, pdf_minimo('parcela 2'))
        _sem_pypdf(monkeypatch)
        with patch(f'{CLIENT}.gerar_carne') as reg_carne, \
                patch(f'{CLIENT}.registrar_cobranca') as reg:
            with pytest.raises(ConsolidacaoIndisponivel) as exc:
                gerar_carne_pdf([p1, p2, p3], contrato)
        assert 'consolidação' in str(exc.value) and 'indisponível' in str(exc.value)
        assert 'ZIP' in str(exc.value)
        assert exc.value.contingencia_zip
        assert not reg_carne.called and not reg.called
        p3.refresh_from_db()
        assert not p3.nosso_numero and not p3.cobranca_id

    def test_pdf_invalido_identifica_parcela_e_contrato(self, cenario_api):
        conta, contrato, (p1, p2, p3) = cenario_api
        _registrar(p1, conta, 1, pdf_minimo('parcela 1'))
        _registrar(p2, conta, 2, PDF_QUEBRADO)
        with patch(f'{CLIENT}.gerar_carne') as reg_carne, \
                patch(f'{CLIENT}.registrar_cobranca') as reg, \
                patch('financeiro.services.carne_service._concatenar_pdfs') as junta:
            with pytest.raises(PdfInvalidoParcela) as exc:
                gerar_carne_pdf([p1, p2, p3], contrato)
        msg = str(exc.value)
        assert f'parcela {p2.numero_parcela} do contrato {contrato.numero_contrato}' in msg
        assert 'nenhuma nova cobrança foi registrada' in msg
        assert exc.value.parcelas == [
            {'contrato': str(contrato.numero_contrato), 'numero_parcela': p2.numero_parcela}]
        # não consolida PDF quebrado nem registra a parcela sem boleto
        assert not junta.called
        assert not reg_carne.called and not reg.called
        p3.refresh_from_db()
        assert not p3.nosso_numero and not p3.cobranca_id

    def test_pdf_vazio_no_gateway_identifica_parcela(self, cenario_api):
        conta, contrato, (p1, p2, _) = cenario_api
        _registrar(p1, conta, 1, pdf_minimo('parcela 1'))
        _registrar(p2, conta, 2, None)
        with patch(f'{CLIENT}.consultar_cobranca',
                   return_value={'sucesso': True, 'pdf_content': b''}), \
                patch(f'{CLIENT}.gerar_carne') as reg_carne:
            with pytest.raises(PdfInvalidoParcela) as exc:
                gerar_carne_pdf([p1, p2], contrato)
        assert exc.value.parcelas[0]['numero_parcela'] == p2.numero_parcela
        assert not reg_carne.called

    def test_offline_pdf_invalido_nao_consome_nosso_numero(self, db):
        imob = ImobiliariaFactory()
        conta = ContaBancariaFactory(imobiliaria=imob, principal=True, nosso_numero_atual=4)
        contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob))
        p1, p2 = list(contrato.parcelas.order_by('numero_parcela')[:2])
        p1.conta_bancaria, p1.nosso_numero = conta, '2'
        p1.status_boleto = StatusBoleto.GERADO
        p1.save()
        resp = MagicMock(status_code=200, content=b'')  # BRCobrança devolve vazio
        with patch('financeiro.services.boleto_service.requests.post', return_value=resp), \
                patch.object(Parcela, 'gerar_boleto') as emitir:
            with pytest.raises(RuntimeError):
                gerar_carne_pdf([p1, p2], contrato)
        assert not emitir.called
        conta.refresh_from_db()
        assert conta.nosso_numero_atual == 4

    def test_offline_pdf_corrompido_identifica_parcela(self, db):
        imob = ImobiliariaFactory()
        conta = ContaBancariaFactory(imobiliaria=imob, principal=True, nosso_numero_atual=4)
        contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob))
        p1, p2 = list(contrato.parcelas.order_by('numero_parcela')[:2])
        p1.conta_bancaria, p1.nosso_numero = conta, '2'
        p1.status_boleto = StatusBoleto.GERADO
        p1.save()
        resp = MagicMock(status_code=200, content=PDF_QUEBRADO)
        with patch('financeiro.services.boleto_service.requests.post', return_value=resp), \
                patch.object(Parcela, 'gerar_boleto') as emitir:
            with pytest.raises(PdfInvalidoParcela, match=f'parcela {p1.numero_parcela} '):
                gerar_carne_pdf([p1, p2], contrato)
        assert not emitir.called
        conta.refresh_from_db()
        assert conta.nosso_numero_atual == 4


class TestNovaTentativa:
    def test_apos_falha_reutiliza_os_existentes_e_registra_uma_vez_so(self, cenario_api):
        conta, contrato, (p1, p2, p3) = cenario_api
        _registrar(p1, conta, 1, pdf_minimo('parcela 1'))
        _registrar(p2, conta, 2, PDF_QUEBRADO)

        with patch(f'{CLIENT}.gerar_carne') as reg_carne:
            with pytest.raises(PdfInvalidoParcela):
                gerar_carne_pdf([p1, p2, p3], contrato)
        assert not reg_carne.called

        # O PDF da parcela 2 é recuperado (segunda via) e o usuário tenta de novo.
        p2.boleto_pdf_db = pdf_minimo('parcela 2')
        p2.save()
        novas = [Parcela.objects.get(pk=p.pk) for p in (p1, p2, p3)]
        cobranca = {'cobranca_id': 'K3', 'nosso_numero': 'N3', 'linha_digitavel': 'L3',
                    'codigo_barras': 'B3', 'ext_ref': 'E3'}
        with patch(f'{CLIENT}.gerar_carne', return_value={
                'sucesso': True, 'carne_pdf_content': pdf_minimo('parcela 3'),
                'cobrancas': [cobranca]}) as reg_carne:
            resultado = gerar_carne_pdf(novas, contrato)
        assert _textos(resultado) == ['parcela 1', 'parcela 2', 'parcela 3']
        # só a parcela sem boleto foi registrada, uma única vez
        assert reg_carne.call_count == 1
        assert len(reg_carne.call_args.args[4]) == 1

        # Terceira vez: nada é registrado; o título da parcela 3 é reimpresso.
        novas = [Parcela.objects.get(pk=p.pk) for p in (p1, p2, p3)]
        assert novas[2].cobranca_id == 'K3'
        with patch(f'{CLIENT}.gerar_carne') as reg_carne, \
                patch(f'{CLIENT}.consultar_cobranca', return_value={
                    'sucesso': True, 'pdf_content': pdf_minimo('parcela 3')}):
            resultado = gerar_carne_pdf(novas, contrato)
        assert not reg_carne.called
        assert _textos(resultado) == ['parcela 1', 'parcela 2', 'parcela 3']

    def test_pdf_invalido_apos_emitir_reaproveita_o_registro(self, cenario_api):
        conta, contrato, (p1, _, _) = cenario_api
        cobranca = {'cobranca_id': 'K1', 'nosso_numero': 'N1', 'linha_digitavel': 'L1',
                    'codigo_barras': 'B1', 'ext_ref': 'E1'}
        with patch(f'{CLIENT}.gerar_carne', return_value={
                'sucesso': True, 'carne_pdf_content': PDF_QUEBRADO,
                'cobrancas': [cobranca]}) as reg_carne:
            with pytest.raises(PdfInvalidoParcela, match='reaproveitados'):
                gerar_carne_pdf([p1], contrato)
        assert reg_carne.call_count == 1

        p1 = Parcela.objects.get(pk=p1.pk)
        assert p1.cobranca_id == 'K1'
        pdf = pdf_minimo('parcela 1')
        with patch(f'{CLIENT}.gerar_carne') as reg_carne, \
                patch(f'{CLIENT}.consultar_cobranca',
                      return_value={'sucesso': True, 'pdf_content': pdf}):
            assert gerar_carne_pdf([p1], contrato) == pdf
        assert not reg_carne.called


class TestMultiplosContratos:
    def test_pdf_invalido_em_um_contrato_nao_registra_parcela_de_outro(self, cenario_api):
        conta, contrato_a, (a1, _, _) = cenario_api  # a1 sem boleto
        contrato_b = ContratoFactory(imovel=ImovelFactory(imobiliaria=conta.imobiliaria))
        b1 = contrato_b.parcelas.order_by('numero_parcela').first()
        _registrar(b1, conta, 9, PDF_QUEBRADO)
        with patch(f'{CLIENT}.gerar_carne') as reg_carne:
            with pytest.raises(PdfInvalidoParcela) as exc:
                gerar_carne_multiplos_contratos([
                    {'contrato': contrato_a, 'parcelas': [a1]},
                    {'contrato': contrato_b, 'parcelas': [b1]},
                ])
        assert exc.value.parcelas == [
            {'contrato': str(contrato_b.numero_contrato), 'numero_parcela': b1.numero_parcela}]
        assert not reg_carne.called

    def test_sem_pypdf_nao_registra_nada(self, cenario_api, monkeypatch):
        conta, contrato_a, (a1, _, _) = cenario_api
        contrato_b = ContratoFactory(imovel=ImovelFactory(imobiliaria=conta.imobiliaria))
        b1 = contrato_b.parcelas.order_by('numero_parcela').first()
        _registrar(b1, conta, 9, pdf_minimo('b1'))
        _sem_pypdf(monkeypatch)
        with patch(f'{CLIENT}.gerar_carne') as reg_carne:
            with pytest.raises(ConsolidacaoIndisponivel):
                gerar_carne_multiplos_contratos([
                    {'contrato': contrato_a, 'parcelas': [a1]},
                    {'contrato': contrato_b, 'parcelas': [b1]},
                ])
        assert not reg_carne.called

    def test_consolida_os_contratos(self, cenario_api):
        conta, contrato_a, (a1, a2, _) = cenario_api
        _registrar(a1, conta, 1, pdf_minimo('a1'))
        _registrar(a2, conta, 2, pdf_minimo('a2'))
        contrato_b = ContratoFactory(imovel=ImovelFactory(imobiliaria=conta.imobiliaria))
        b1 = contrato_b.parcelas.order_by('numero_parcela').first()
        _registrar(b1, conta, 9, pdf_minimo('b1'))
        resultado = gerar_carne_multiplos_contratos([
            {'contrato': contrato_a, 'parcelas': [a1, a2]},
            {'contrato': contrato_b, 'parcelas': [b1]},
        ])
        assert _textos(resultado) == ['a1', 'a2', 'b1']


class TestContingenciaZip:
    def test_endpoint_sem_pypdf_responde_409_com_contingencia(
            self, cenario_api, staff_cli, monkeypatch):
        conta, contrato, (p1, p2, _) = cenario_api
        _registrar(p1, conta, 1, pdf_minimo('parcela 1'))
        _registrar(p2, conta, 2, pdf_minimo('parcela 2'))
        _sem_pypdf(monkeypatch)
        resp = _post_carne(staff_cli, contrato, [p1, p2])
        assert resp.status_code == 409
        dados = resp.json()
        assert dados['contingencia_zip'] is True
        assert 'indisponível' in dados['erro']

    def test_endpoint_pdf_invalido_lista_parcela_com_problema(self, cenario_api, staff_cli):
        conta, contrato, (p1, p2, _) = cenario_api
        _registrar(p1, conta, 1, pdf_minimo('parcela 1'))
        _registrar(p2, conta, 2, PDF_QUEBRADO)
        resp = _post_carne(staff_cli, contrato, [p1, p2])
        assert resp.status_code == 409
        dados = resp.json()
        assert dados['contingencia_zip'] is True
        assert dados['parcelas_com_problema'] == [
            {'contrato': str(contrato.numero_contrato), 'numero_parcela': p2.numero_parcela}]

    def test_zip_traz_os_pdfs_individuais_sem_emitir(self, cenario_api, staff_cli, monkeypatch):
        conta, contrato, (p1, p2, p3) = cenario_api
        pdfs = {p1.pk: pdf_minimo('parcela 1'), p2.pk: pdf_minimo('parcela 2')}
        _registrar(p1, conta, 1, pdfs[p1.pk])
        _registrar(p2, conta, 2, pdfs[p2.pk])
        _sem_pypdf(monkeypatch)  # a contingência funciona sem a biblioteca
        with patch(f'{CLIENT}.gerar_carne') as reg_carne, \
                patch(f'{CLIENT}.registrar_cobranca') as reg:
            resp = _post_carne(staff_cli, contrato, [p1, p2, p3], formato='zip')
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'application/zip'
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        for p in (p1, p2):
            nome = f'boleto_{contrato.numero_contrato}_parcela_{p.numero_parcela:03d}.pdf'
            assert zf.read(nome) == pdfs[p.pk]
        leia_me = zf.read('LEIA-ME_pendencias.txt').decode()
        assert f'parcela {p3.numero_parcela} do contrato {contrato.numero_contrato}' in leia_me
        assert 'sem boleto emitido' in leia_me
        assert not reg_carne.called and not reg.called
        p3.refresh_from_db()
        assert not p3.nosso_numero

    def test_zip_lista_pdf_invalido_como_pendencia(self, cenario_api, staff_cli):
        conta, contrato, (p1, p2, _) = cenario_api
        _registrar(p1, conta, 1, pdf_minimo('parcela 1'))
        _registrar(p2, conta, 2, PDF_QUEBRADO)
        resp = _post_carne(staff_cli, contrato, [p1, p2], formato='zip')
        assert resp.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        assert len([n for n in zf.namelist() if n.endswith('.pdf')]) == 1
        assert 'PDF vazio ou corrompido' in zf.read('LEIA-ME_pendencias.txt').decode()

    def test_zip_sem_nenhum_boleto_responde_409(self, cenario_api, staff_cli):
        _, contrato, (p1, _, _) = cenario_api
        resp = _post_carne(staff_cli, contrato, [p1], formato='zip')
        assert resp.status_code == 409
        assert 'Nenhum boleto disponível' in resp.json()['erro']

    def test_zip_do_contrato_usa_copia_individual_gravada(self, db, staff_cli):
        """Bug 44: emissão individual (arquivo com nome) não é reimpressa."""
        from financeiro.services.boleto_service import BoletoService
        imob = ImobiliariaFactory()
        conta = ContaBancariaFactory(imobiliaria=imob, principal=True)
        contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob))
        p1 = contrato.parcelas.order_by('numero_parcela').first()
        individual = pdf_minimo('individual')
        p1.conta_bancaria, p1.nosso_numero = conta, '2'
        p1.status_boleto = StatusBoleto.GERADO
        p1.boleto_pdf.name = 'boletos/inexistente.pdf'  # arquivo perdido no storage
        p1.boleto_pdf_db = individual
        p1.save()
        with patch.object(BoletoService, 'gerar_carne') as reimp:
            resp = staff_cli.get(reverse('financeiro:download_zip_boletos',
                                         kwargs={'contrato_id': contrato.pk}))
        assert resp.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        assert zf.namelist() == [f'boleto_{contrato.numero_contrato}_parcela_{p1.numero_parcela:03d}.pdf']
        assert zf.read(zf.namelist()[0]) == individual
        assert not reimp.called


def test_carne_indisponivel_e_runtime_error():
    """Compatibilidade: quem já trata RuntimeError continua tratando."""
    assert issubclass(CarneIndisponivel, RuntimeError)
