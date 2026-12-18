"""
Configuração global do pytest para testes

Desenvolvedor: Maxwell da Silva Oliveira <maxwbh@gmail.com>
"""

import pytest
from pytest_factoryboy import register
from django.test import Client

# Importar todas as factories
from tests.fixtures.factories import (
    UserFactory,
    SuperUserFactory,
    ContabilidadeFactory,
    ImobiliariaFactory,
    ContaBancariaFactory,
    ImovelFactory,
    CompradorFactory,
    ContratoFactory,
    ParcelaFactory,
    ReajusteFactory,
    HistoricoPagamentoFactory,
    ArquivoRetornoFactory,
    # CNAB
    ArquivoRemessaFactory,
    ItemRemessaFactory,
    ItemRetornoFactory,
    # Notificações
    ConfiguracaoEmailFactory,
    ConfiguracaoSMSFactory,
    ConfiguracaoWhatsAppFactory,
    NotificacaoFactory,
    TemplateNotificacaoFactory,
    RegraNotificacaoFactory,
    # Portal do Comprador
    AcessoCompradorFactory,
    LogAcessoCompradorFactory,
    # Core
    AcessoUsuarioFactory,
)

# Registrar factories para uso automático nos testes
# Isso permite usar fixtures como 'user', 'imobiliaria', etc.
register(UserFactory)
register(SuperUserFactory, 'superuser')
register(ContabilidadeFactory)
register(ImobiliariaFactory)
register(ContaBancariaFactory)
register(ImovelFactory)
register(CompradorFactory)
register(ContratoFactory)
register(ParcelaFactory)
register(ReajusteFactory)
register(HistoricoPagamentoFactory)
register(ArquivoRetornoFactory)
# CNAB
register(ArquivoRemessaFactory)
register(ItemRemessaFactory)
register(ItemRetornoFactory)
# Notificações
register(ConfiguracaoEmailFactory)
register(ConfiguracaoSMSFactory)
register(ConfiguracaoWhatsAppFactory)
register(NotificacaoFactory)
register(TemplateNotificacaoFactory)
register(RegraNotificacaoFactory)
# Portal do Comprador
register(AcessoCompradorFactory)
register(LogAcessoCompradorFactory)
# Core
register(AcessoUsuarioFactory)


# =============================================================================
# FIXTURES GLOBAIS
# =============================================================================

@pytest.fixture(autouse=True)
def _modo_teste_notificacoes_desligado(settings):
    """
    TEST_MODE vem do ambiente e, na falta dele, vale True (padrão seguro, D01).
    A suíte verifica os envios aos destinatários reais (outbox/mocks), então
    desliga o modo de teste por padrão. Testes do modo de teste o ligam.
    """
    settings.TEST_MODE = False
    settings.TEST_RECIPIENT_EMAIL = ''
    settings.TEST_RECIPIENT_PHONE = ''


@pytest.fixture(autouse=True)
def _limpa_cache_entre_testes():
    """
    O cache (LocMem) guarda contadores de limite de tentativas por IP e por
    documento (login, cadastro e recuperação do portal). Todos os testes usam
    o mesmo IP (127.0.0.1); sem limpar, um teste herdaria o limite de outro.
    """
    from django.core.cache import cache
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def api_client():
    """Cliente HTTP do Django (sem DRF)"""
    return Client()


@pytest.fixture
def client():
    """Cliente HTTP do Django"""
    return Client()


@pytest.fixture
def requests_mock():
    """Mock para requisições HTTP usando requests-mock"""
    import requests_mock as rm
    with rm.Mocker() as m:
        yield m


@pytest.fixture
def authenticated_client(db, user_factory):
    """Cliente HTTP autenticado"""
    client = Client()
    user = user_factory(password='testpass123')
    client.login(username=user.username, password='testpass123')
    return client


@pytest.fixture
def authenticated_api_client(db, user_factory):
    """Cliente HTTP autenticado (alias)"""
    client = Client()
    user = user_factory(password='testpass123')
    client.force_login(user)
    return client


@pytest.fixture
def admin_client(db, superuser_factory):
    """Cliente HTTP autenticado como admin"""
    client = Client()
    admin = superuser_factory(password='admin123')
    client.login(username=admin.username, password='admin123')
    return client


@pytest.fixture
def admin_api_client(db, superuser_factory):
    """Cliente HTTP autenticado como admin (alias)"""
    client = Client()
    admin = superuser_factory(password='admin123')
    client.force_login(admin)
    return client


@pytest.fixture
def client_logged_in(db, user_factory):
    """Cliente HTTP autenticado como usuário comum (alias)"""
    client = Client()
    user = user_factory(password='testpass123')
    client.force_login(user)
    return client


@pytest.fixture
def client_admin(db, super_user_factory):
    """Cliente HTTP autenticado como admin"""
    client = Client()
    admin = super_user_factory(password='admin123')
    client.force_login(admin)
    return client


# =============================================================================
# FIXTURES ESPECÍFICAS DE COMPRADOR
# =============================================================================

@pytest.fixture
def comprador_pf(db):
    """Comprador Pessoa Física para testes"""
    from core.models import Comprador
    return Comprador.objects.create(
        tipo_pessoa='PF',
        nome='João da Silva',
        cpf='123.456.789-01',
        email='joao@teste.com',
        telefone='(31) 3333-4444',
        celular='(31) 99999-8888',
    )


@pytest.fixture
def comprador_pj(db):
    """Comprador Pessoa Jurídica para testes"""
    from core.models import Comprador
    return Comprador.objects.create(
        tipo_pessoa='PJ',
        nome='Empresa Teste LTDA',
        cnpj='12.345.678/0001-90',
        email='empresa@teste.com',
        telefone='(31) 3333-5555',
        celular='(31) 88888-7777',
    )


# =============================================================================
# FIXTURES DE DADOS COMUNS
# =============================================================================

@pytest.fixture
def contrato_completo(db, contrato_factory, conta_bancaria_factory):
    """
    Cria um contrato completo com:
    - Contabilidade
    - Imobiliária com conta bancária
    - Imóvel
    - Comprador
    - Contrato
    - 12 Parcelas
    """
    contrato = contrato_factory(numero_parcelas=12)
    conta_bancaria_factory(imobiliaria=contrato.imobiliaria)

    # Gerar parcelas
    contrato.gerar_parcelas()

    return contrato


@pytest.fixture
def parcela_vencida(db, parcela_factory):
    """Cria uma parcela vencida (30 dias atrás)"""
    from datetime import date, timedelta
    return parcela_factory(
        data_vencimento=date.today() - timedelta(days=30),
    )


@pytest.fixture
def parcela_paga(db, parcela_factory, historico_pagamento_factory):
    """Cria uma parcela já paga"""
    parcela = parcela_factory(pago=True)
    historico_pagamento_factory(parcela=parcela)
    return parcela


# =============================================================================
# FIXTURES DE MOCKS
# =============================================================================

@pytest.fixture
def mock_brcobranca_success(requests_mock):
    """Mock da API BRCobranca retornando sucesso com headers X-* (PR#33)."""
    from django.conf import settings
    brcobranca_url = getattr(settings, 'BRCOBRANCA_URL', 'http://localhost:9292')
    _x_headers = {
        'X-Nosso-Numero-Formatado': '00012340000000018',
        'X-Nosso-Numero':           '000000018',
        'X-Nosso-Numero-DV':        '3',
        'X-Codigo-Barras':          '00190000090012340000000001810000000000100000',
        'X-Linha-Digitavel':        '00190.00009 00123.400000 00001.810000 1 00000100000',
    }
    _data_json = {
        'linha_digitavel':       '00190.00009 00123.400000 00001.810000 1 00000100000',
        'codigo_barras':         '00190000090012340000000001810000000000100000',
        'nosso_numero':          '000000018',
        'nosso_numero_formatado':'00012340000000018',
        'nosso_numero_dv':       '3',
        'agencia_conta_boleto':  '1234-5 / 00001-8',
    }
    for url in {brcobranca_url, 'http://localhost:9292', 'https://brcobranca-api.onrender.com',
                'https://brcobranca-api-m4q9.onrender.com'}:
        requests_mock.get(
            f'{url}/api/boleto',
            content=b'%PDF-1.4 Mock PDF Content',
            status_code=200,
            headers=_x_headers,
        )
        requests_mock.get(
            f'{url}/api/boleto/data',
            json=_data_json,
            status_code=200,
        )
        # POST /api/boleto/multi: form-data, resposta JSON (include_data=true)
        import base64 as _b64
        _pdf_b64 = _b64.b64encode(b'%PDF-1.4 Mock Carne PDF').decode()
        requests_mock.post(
            f'{url}/api/boleto/multi',
            json={
                'total': 1,
                'boletos': [{
                    'bank': 'banco_brasil',
                    'nosso_numero': '000000018',
                    'nosso_numero_formatado': '00012340000000018',
                    'nosso_numero_dv': '3',
                    'linha_digitavel': '00190.00009 00123.400000 00001.810000 1 00000100000',
                    'codigo_barras': '00190000090012340000000001810000000000100000',
                }],
                'content_base64': _pdf_b64,
            },
            status_code=200,
        )
        # GET /api/health: warm-up do lote de remessa (acorda o Render free)
        requests_mock.get(f'{url}/api/health', json={'status': 'ok'}, status_code=200)
        # POST /api/remessa: query params bank/type, form-data data
        requests_mock.post(f'{url}/api/remessa', content=b'CB280500.REM', status_code=200)
        # POST /api/retorno: query params bank/type, form-data data (campo 'data')
        requests_mock.post(
            f'{url}/api/retorno',
            json=[{'nosso_numero': '000000018', 'codigo_ocorrencia': '06', 'valor_pago': '1000.00'}],
            status_code=200,
        )
    return requests_mock


@pytest.fixture
def mock_brcobranca_error(requests_mock):
    """Mock da API BRCobranca retornando erro 500"""
    from django.conf import settings
    brcobranca_url = getattr(settings, 'BRCOBRANCA_URL', 'http://localhost:9292')
    for url in {brcobranca_url, 'http://localhost:9292', 'https://brcobranca-api.onrender.com',
                'https://brcobranca-api-m4q9.onrender.com'}:
        requests_mock.get(
            f'{url}/api/boleto',
            json={'erro': 'Erro interno do servidor'},
            status_code=500
        )
    return requests_mock


@pytest.fixture
def mock_banco_central_success(requests_mock):
    """Mock da API do Banco Central retornando índices"""
    requests_mock.get(
        'https://api.bcb.gov.br/dados/serie/bcdata.sgs.433/dados',
        json=[
            {
                'data': '01/01/2023',
                'valor': '5.79'
            }
        ],
        status_code=200
    )
    return requests_mock


@pytest.fixture
def mock_viacep_success(requests_mock):
    """Mock da API ViaCEP retornando endereço"""
    requests_mock.get(
        'https://viacep.com.br/ws/35702000/json/',
        json={
            'cep': '35702-000',
            'logradouro': 'Rua Teste',
            'bairro': 'Centro',
            'localidade': 'Sete Lagoas',
            'uf': 'MG'
        },
        status_code=200
    )
    return requests_mock


@pytest.fixture
def mock_twilio_sms(mocker):
    """Mock do cliente Twilio SMS"""
    mock_client = mocker.MagicMock()
    mock_message = mocker.MagicMock()
    mock_message.sid = 'SM00000000000000000000000000000000'
    mock_client.messages.create.return_value = mock_message
    mocker.patch('notificacoes.services.Client', return_value=mock_client)
    return mock_client


@pytest.fixture
def mock_twilio_whatsapp(mocker):
    """Mock do cliente Twilio WhatsApp"""
    mock_client = mocker.MagicMock()
    mock_message = mocker.MagicMock()
    mock_message.sid = 'MM00000000000000000000000000000000'
    mock_client.messages.create.return_value = mock_message
    mocker.patch('notificacoes.services.Client', return_value=mock_client)
    return mock_client


@pytest.fixture
def mock_twilio_error(mocker):
    """Mock do cliente Twilio retornando erro"""
    from twilio.base.exceptions import TwilioRestException
    mock_client = mocker.MagicMock()
    mock_client.messages.create.side_effect = TwilioRestException(
        status=400, uri='/Messages', msg='Invalid phone number'
    )
    mocker.patch('notificacoes.services.Client', return_value=mock_client)
    return mock_client


@pytest.fixture
def mock_ibge_ipca(requests_mock):
    """Mock da API IBGE retornando série IPCA (código 433)"""
    requests_mock.get(
        'https://servicodados.ibge.gov.br/api/v3/agregados/1737/periodos/202301|202302|202303|202304|202305|202306|202307|202308|202309|202310|202311|202312/variaveis/2266?localidades=N1[all]',
        json=[{
            'id': '2266',
            'resultados': [{
                'series': [{
                    'serie': {
                        '202301': '0.53', '202302': '0.84', '202303': '0.71',
                        '202304': '0.61', '202305': '0.23', '202306': '-0.08',
                        '202307': '0.12', '202308': '0.23', '202309': '0.26',
                        '202310': '0.24', '202311': '0.28', '202312': '0.62',
                    }
                }]
            }]
        }],
        status_code=200
    )
    # Also mock the BCB fallback URL (SGS série 433)
    requests_mock.get(
        'https://api.bcb.gov.br/dados/serie/bcdata.sgs.433/dados',
        json=[{'data': '01/12/2023', 'valor': '4.62'}],
        status_code=200
    )
    return requests_mock


@pytest.fixture
def mock_ibge_inpc(requests_mock):
    """Mock da API IBGE retornando série INPC (código 188)"""
    requests_mock.get(
        'https://api.bcb.gov.br/dados/serie/bcdata.sgs.188/dados',
        json=[{'data': '01/12/2023', 'valor': '3.74'}],
        status_code=200
    )
    return requests_mock


@pytest.fixture
def mock_smtp(settings, mailoutbox):
    """Mock do SMTP — usa o backend locmem do Django"""
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    return mailoutbox


@pytest.fixture
def mock_ibge_error(requests_mock):
    """Mock da API IBGE retornando erro"""
    requests_mock.get(
        'https://api.bcb.gov.br/dados/serie/bcdata.sgs.433/dados',
        status_code=503
    )
    return requests_mock


# =============================================================================
# CONFIGURAÇÕES DE TESTE
# =============================================================================

@pytest.fixture(autouse=True)
def configure_test_settings(settings):
    """Configurações específicas para testes"""
    settings.DEBUG = False
    settings.CELERY_TASK_ALWAYS_EAGER = True  # Executa tasks síncronamente
    settings.CELERY_TASK_EAGER_PROPAGATES = True
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    # Use simpler static files storage to avoid collectstatic requirement
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    # Disable HTTPS redirect for tests
    settings.SECURE_SSL_REDIRECT = False
    # Add humanize for template tag support
    if 'django.contrib.humanize' not in settings.INSTALLED_APPS:
        settings.INSTALLED_APPS = list(settings.INSTALLED_APPS) + ['django.contrib.humanize']
    # Disable anti-enumeration middleware in tests to prevent IP banning from 403/404 test cases
    settings.MIDDLEWARE = [
        m for m in settings.MIDDLEWARE
        if 'AntiEnumeracao' not in m
    ]
    return settings


# =============================================================================
# HELPERS
# =============================================================================

@pytest.fixture
def assert_redirects():
    """Helper para validar redirects"""
    def _assert_redirects(response, expected_url, status_code=302):
        assert response.status_code == status_code
        assert response.url == expected_url
    return _assert_redirects


@pytest.fixture
def assert_contains():
    """Helper para validar conteúdo de resposta"""
    def _assert_contains(response, text, count=None):
        content = response.content.decode('utf-8')
        if count is None:
            assert text in content
        else:
            assert content.count(text) == count
    return _assert_contains
