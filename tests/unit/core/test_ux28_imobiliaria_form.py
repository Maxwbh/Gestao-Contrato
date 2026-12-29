"""UX28 — cadastro de imobiliária e contas: ajuda contextual no lugar de texto fixo."""
import pytest
from django.urls import reverse


@pytest.fixture
def imob(db):
    from tests.fixtures.factories import ImobiliariaFactory
    return ImobiliariaFactory()


@pytest.fixture
def html(client, django_user_model, imob):
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    resp = client.get(reverse('core:editar_imobiliaria', args=[imob.pk]))
    assert resp.status_code == 200
    return resp.content.decode()


def test_textos_fixos_removidos(html):
    for texto in ('(CEP preenche automaticamente)', '0,0333% = 1% ao mês</small>',
                  '2 dígitos obrigatórios', 'Obrigatório para Caixa Econômica</small>',
                  'Número sequencial da remessa CNAB</small>',
                  'Recomendado: fundo transparente (PNG). Será exibida'):
        assert texto not in html


def test_ajudas_contextuais_presentes(html):
    for rotulo in ('Logo', 'Juros ao dia', 'Dias sem encargos', 'Convênio', 'Posto', 'Byte IDT',
                   'Tipo de emissão', 'Código do beneficiário', 'Certificado', 'Ambiente',
                   'Provedor de cobrança', 'Modelo do boleto', 'Sequencial de remessa',
                   'Juros do parcelamento', 'Máximo de parcelas', 'Valor mínimo por parcela'):
        assert f'aria-label="Ajuda: {rotulo}"' in html, rotulo


def test_byte_idt_lista_e_emissao_somente_leitura(html):
    assert '<select class="form-select" id="byte_idt" name="byte_idt">' in html
    assert '<option value="2">2 — Beneficiário, padrão</option>' in html
    # D02: Caixa — 4 preenchido sozinho, somente leitura (sem combobox de 1 opção)
    assert '<select class="form-select" id="emissao"' not in html
    assert '<input type="hidden" id="emissao" name="emissao" value="">' in html
    assert 'id="emissao_exibicao" value="4 — Beneficiário"' in html
    # valor antigo fora da lista não se perde ao editar
    assert 'function _valorSelect(id, valor)' in html
    assert "_valorEmissao(conta.emissao);" in html


def test_posto_aceita_so_digitos(html):
    assert 'id="posto" name="posto"' in html
    assert 'inputmode="numeric" pattern="[0-9]{2}"' in html


def test_aviso_producao_so_quando_ativo(html):
    assert 'id="aviso_producao" role="status"' in html
    assert 'alert alert-warning py-1 px-2 small mt-2 mb-0 d-none" id="aviso_producao"' in html
    assert "av.classList.toggle('d-none', sel.value !== 'producao')" in html


def test_codigo_beneficiario_asterisco_dinamico(html):
    assert 'id="label-codigo-beneficiario">Código do beneficiário</label>' in html
    assert "codBenef.toggleAttribute('required', caixa)" in html
