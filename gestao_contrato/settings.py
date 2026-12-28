"""
Django settings for gestao_contrato project.
Sistema de Gestão de Contratos de Venda de Imóveis

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
Empresa: M&S do Brasil LTDA
LinkedIn: https://www.linkedin.com/in/maxwbh/
GitHub: https://github.com/Maxwbh/
"""

import os
from pathlib import Path
import dj_database_url
from decouple import config, Csv

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = config('SECRET_KEY', default='django-insecure-dev-key-change-in-production')

# ── Hashids URL obfuscation (U-01) ───────────────────────────────────────────
HASHIDS_SALT = SECRET_KEY[:20]
HASHIDS_MIN_LENGTH = 6

# ── Cifra de segredos em repouso (credenciais de banco / token bapi_) ─────────
# base64 urlsafe de 32 bytes (Fernet.generate_key()). Se vazia, core.crypto
# deriva do SECRET_KEY (ok em dev; defina explicitamente em produção).
CREDENTIALS_ENCRYPTION_KEY = config('CREDENTIALS_ENCRYPTION_KEY', default='')

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = config('DEBUG', default=False, cast=bool)

# ALLOWED_HOSTS configuration
ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='', cast=Csv())

# Se ALLOWED_HOSTS estiver vazio, adicionar padrões
if not ALLOWED_HOSTS:
    ALLOWED_HOSTS = ['localhost', '127.0.0.1', '.onrender.com']
else:
    # Sempre incluir .onrender.com para funcionamento no Render
    if '.onrender.com' not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append('.onrender.com')

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',

    # Third party apps
    'crispy_forms',
    'crispy_bootstrap5',
    'django_celery_beat',
    'rest_framework',
    'drf_spectacular',
    'drf_spectacular_sidecar',  # Serve os assets do Swagger/Redoc localmente (sem CDN)

    # Local apps
    'accounts',
    'core',
    'contratos',
    'financeiro',
    'notificacoes',
    'portal_comprador',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    # Revisão do portal (P2): sessão do comprador expira após inatividade
    # (só a sessão aberta pelo login do portal; a da equipe não muda).
    'portal_comprador.middleware.InatividadeCompradorMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'core.middleware.TrocaSenhaObrigatoriaMiddleware',  # HU-28: senha inicial → troca no 1º acesso
    'core.middleware.IsolamentoAcessoMiddleware',  # HU-21/HU-28: portal × operação + tenant
    'core.middleware.AntiEnumeracaoMiddleware',  # D-01: anti-enumeration
]

# HU-28.4: auto-registro aberto desativado — só administradores cadastram usuários.
PERMITIR_AUTO_REGISTRO = config('PERMITIR_AUTO_REGISTRO', default=False, cast=bool)

# HU-28 / D10: validade (em horas) do convite para o usuário definir a senha.
# Independente da recuperação de senha (PASSWORD_RESET_TIMEOUT).
USER_INVITATION_TIMEOUT_HOURS = config('USER_INVITATION_TIMEOUT_HOURS', default=72, cast=int)

# D-03: Security headers — sempre ativos (não apenas em produção)
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'

ROOT_URLCONF = 'gestao_contrato.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.system_info',
            ],
        },
    },
]

WSGI_APPLICATION = 'gestao_contrato.wsgi.application'

# Database
# https://docs.djangoproject.com/en/4.2/ref/settings/#databases

if config('DATABASE_URL', default=None):
    DATABASES = {
        'default': dj_database_url.config(
            default=config('DATABASE_URL'),
            # pgBouncer transaction mode: manter conn_max_age=0 para que Django
            # nao tente reutilizar conexoes entre requests (cada transacao pode
            # ir para um backend diferente no pool).
            conn_max_age=0,
            conn_health_checks=False,
        )
    }
    import sys as _sys
    _is_testing = 'pytest' in _sys.modules or (
        len(_sys.argv) > 1 and _sys.argv[1] == 'test'
    )
    _db_engine = DATABASES['default'].get('ENGINE', '')
    _is_pg = 'postgresql' in _db_engine
    _is_mysql = 'mysql' in _db_engine
    _is_oracle = 'oracle' in _db_engine

    if not _is_testing:
        if _is_pg:
            # DB-01/DB-03: search_path e opções apenas para PostgreSQL
            DATABASES['default']['OPTIONS'] = {
                'options': '-c search_path=gestao_contrato'
            }
        elif _is_mysql:
            # DB-03: opções específicas para MySQL
            DATABASES['default']['OPTIONS'] = {
                'charset': 'utf8mb4',
                'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
            }
        elif _is_oracle:
            # DB-03: opções específicas para Oracle
            DATABASES['default']['OPTIONS'] = {'threaded': True}
        else:
            DATABASES['default']['OPTIONS'] = {}
    else:
        # Testes: usar schema public (sem multi-tenant; evita erros de schema ausente)
        DATABASES['default']['OPTIONS'] = {}

    # Banco de teste: nome fixo, schema public
    DATABASES['default']['TEST'] = {
        'NAME': 'test_gestao_contrato',
    }

    if _is_pg:
        # pgBouncer transaction mode: desabilitar cursores nomeados server-side.
        # Django usa cursores nomeados para iterar querysets grandes (fetchmany),
        # mas pgBouncer pode rotear fetchmany() para um backend diferente do cursor,
        # causando "cursor X does not exist". DISABLE_SERVER_SIDE_CURSORS=True faz
        # Django buscar todas as linhas de uma vez (sem cursor nomeado).
        DATABASES['default']['DISABLE_SERVER_SIDE_CURSORS'] = True

    # DB-01: Signal para garantir search_path em cada conexao (somente PostgreSQL)
    if _is_pg and not _is_testing:
        from django.db.backends.signals import connection_created

        def set_search_path(sender, connection, **kwargs):
            if connection.vendor == 'postgresql':
                cursor = connection.cursor()
                cursor.execute("SET search_path TO gestao_contrato")
        connection_created.connect(set_search_path)
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

# Password validation
# https://docs.djangoproject.com/en/4.2/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Login/Logout URLs
LOGIN_URL = 'accounts:login'
LOGIN_REDIRECT_URL = 'core:dashboard'
LOGOUT_REDIRECT_URL = 'accounts:login'

# Internationalization
# https://docs.djangoproject.com/en/4.2/topics/i18n/

LANGUAGE_CODE = 'pt-br'

TIME_ZONE = 'America/Sao_Paulo'

USE_I18N = True

USE_TZ = True

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/4.2/howto/static-files/

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Adicionar STATICFILES_DIRS apenas se o diretório existir
STATICFILES_DIRS = []
static_dir = BASE_DIR / 'static'
if static_dir.exists():
    STATICFILES_DIRS = [static_dir]

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Default primary key field type
# https://docs.djangoproject.com/en/4.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Crispy Forms
CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"
CRISPY_TEMPLATE_PACK = "bootstrap5"

# Cache
# Com REDIS_URL (Key Value do Render, injetado no serviço web) e fora dos
# testes: Redis compartilhado pelos workers do gunicorn — limites de tentativas
# do portal, trava da 2ª via e throttle do warm-up do Cobrança_API valem para o
# serviço inteiro. Queda do Redis não derruba o site (core.cache). Nos testes e
# sem REDIS_URL: LocMem. Ver gestao_contrato/cache_config.py.
import sys as _sys_cache
from gestao_contrato.cache_config import configuracao_cache as _configuracao_cache
EM_TESTE = 'pytest' in _sys_cache.modules or (
    len(_sys_cache.argv) > 1 and _sys_cache.argv[1] == 'test'
)
CACHES = _configuracao_cache(
    config('REDIS_URL', default=''),
    EM_TESTE,
    prefixo=config('CACHE_KEY_PREFIX', default='gc'),
    connect_timeout=config('CACHE_REDIS_CONNECT_TIMEOUT', default=1.0, cast=float),
    socket_timeout=config('CACHE_REDIS_SOCKET_TIMEOUT', default=1.0, cast=float),
)

# Celery Configuration
CELERY_BROKER_URL = config('REDIS_URL', default='redis://localhost:6379/0')
CELERY_RESULT_BACKEND = config('REDIS_URL', default='redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'

# =============================================================================
# Parâmetros operacionais — valores padrão (bootstrap)
# Estes valores são usados apenas na primeira inicialização ou em testes.
# Em produção, CoreConfig.ready() sobrescreve estas configurações com os
# valores armazenados em ParametroSistema (banco de dados).
# Para alterar em produção: Admin → Gestão Principal → Parâmetros do Sistema.
# =============================================================================

# Email Configuration
# Todo e-mail passa pelo backend do modo de teste (notificacoes/email_backend.py),
# que repassa ao backend real. O parâmetro EMAIL_BACKEND do banco (Admin) é
# aplicado em EMAIL_BACKEND_REAL por core.parametros.aplicar_em_settings().
EMAIL_BACKEND = 'notificacoes.email_backend.ModoTesteEmailBackend'
EMAIL_BACKEND_REAL = 'django.core.mail.backends.console.EmailBackend'
EMAIL_HOST = 'localhost'
EMAIL_PORT = 587
EMAIL_USE_TLS = True
EMAIL_USE_SSL = False
EMAIL_HOST_USER = ''
EMAIL_HOST_PASSWORD = ''
DEFAULT_FROM_EMAIL = 'noreply@gestaocontrato.com.br'
EMAIL_TIMEOUT = 10
# Chave da API do Brevo (notificacoes.email_brevo.BrevoEmailBackend). Só do
# ambiente: não é parâmetro do banco e nunca aparece no Admin.
BREVO_API_KEY = config('BREVO_API_KEY', default='')

# Twilio Configuration (SMS e WhatsApp)
TWILIO_ACCOUNT_SID = ''
TWILIO_AUTH_TOKEN = ''
TWILIO_PHONE_NUMBER = ''
TWILIO_WHATSAPP_NUMBER = ''
TWILIO_STATUS_CALLBACK_URL = ''

# Bounce Monitoring (IMAP)
BOUNCE_EMAIL_ADDRESS = ''
BOUNCE_IMAP_HOST = 'imap.zoho.com'
BOUNCE_IMAP_PORT = 993
BOUNCE_IMAP_USER = ''
BOUNCE_IMAP_PASSWORD = ''
BOUNCE_IMAP_FOLDER = 'INBOX'

# Supabase (acesso direto via cliente Python, se necessário)
SUPABASE_URL = config('SUPABASE_URL', default='')
SUPABASE_KEY = config('SUPABASE_KEY', default='')

# Modo de Teste das notificações (decisão D01) — lido SOMENTE do ambiente.
# Desenvolvimento e homologação: TEST_MODE=True. Produção: TEST_MODE=False.
# Sem a variável, vale True (padrão seguro: nada vai ao destinatário real).
# PRODUÇÃO PRECISA DE TEST_MODE=False EXPLÍCITO no .env, senão não notifica.
# Em modo de teste, cada envio vai só ao destinatário de teste do canal; sem
# ele, o envio é bloqueado (nunca cai no destinatário real).
# Não são sobrescritos pelos Parâmetros do Sistema (ver core/parametros.py).
TEST_MODE = config('TEST_MODE', default=True, cast=bool)
TEST_RECIPIENT_EMAIL = config('TEST_RECIPIENT_EMAIL', default='')
TEST_RECIPIENT_PHONE = config('TEST_RECIPIENT_PHONE', default='')

# =============================================================================
# REST FRAMEWORK (DRF) + drf-spectacular (Swagger/OpenAPI)
# =============================================================================

REST_FRAMEWORK = {
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 25,
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'Gestão de Contratos — API',
    'DESCRIPTION': (
        'Referência da API interna do sistema de **Gestão de Contratos '
        'Imobiliários**.\n\n'
        '## Autenticação\n'
        'Os endpoints exigem **sessão autenticada do Django** (cookie `sessionid`); '
        'faça login em `/accounts/login/`. Clique em **Authorize** e mantenha a '
        'sessão ativa para testar as rotas pela própria página.\n\n'
        '## Sobre esta documentação\n'
        'A aplicação usa *views* Django tradicionais (respostas `JsonResponse`), '
        'e não *viewsets* do DRF. Por isso, os endpoints abaixo são um '
        '**catálogo curado** dos fluxos mais estáveis, descrito manualmente — '
        'não uma varredura automática de todas as ~100 rotas `api/`.\n\n'
        '## Grupos\n'
        '- **Utilidades** — consultas de CEP e CNPJ\n'
        '- **Contas Bancárias** — CRUD das contas (credenciais cifradas)\n'
        '- **Conciliação** — indicadores da cobrança registrada\n'
    ),
    'VERSION': ((BASE_DIR / 'VERSION').read_text().strip() if (BASE_DIR / 'VERSION').exists() else '3.2'),
    'SERVE_INCLUDE_SCHEMA': False,
    'CONTACT': {
        'name': 'Maxwell da Silva Oliveira',
        'email': 'maxwbh@gmail.com',
    },
    'LICENSE': {'name': 'MIT', 'url': 'https://github.com/Maxwbh/Gestao-Contrato/blob/master/LICENSE'},
    # Assets servidos localmente (sem CDN) via drf-spectacular-sidecar.
    'SWAGGER_UI_DIST': 'SIDECAR',
    'SWAGGER_UI_FAVICON_HREF': 'SIDECAR',
    'REDOC_DIST': 'SIDECAR',
    'SWAGGER_UI_SETTINGS': {
        'deepLinking': True,
        'persistAuthorization': True,
        'displayOperationId': False,
        'docExpansion': 'list',
        'defaultModelsExpandDepth': -1,
    },
    # Mantém o hook padrão de enums e injeta o catálogo curado de endpoints
    # (a API usa views Django puras, não introspectáveis pelo DRF).
    'POSTPROCESSING_HOOKS': [
        'drf_spectacular.hooks.postprocess_schema_enums',
        'gestao_contrato.api_docs.add_curated_paths',
    ],
    'COMPONENT_SPLIT_REQUEST': True,
    'SORT_OPERATIONS': False,
}

# Notificações
NOTIFICACAO_DIAS_ANTECEDENCIA = 5
NOTIFICACAO_DIAS_INADIMPLENCIA = 3

# Tarefas Agendadas
TASK_TOKEN = None

# BRCobrança
BRCOBRANCA_URL = config('BRCOBRANCA_URL', default='http://localhost:9292')
BRCOBRANCA_TIMEOUT = 60
BRCOBRANCA_MAX_TENTATIVAS = 3
BRCOBRANCA_DELAY_INICIAL = 2
# Espera máxima por tentativa ao tratar 429 na remessa (respeita Retry-After, com teto)
BRCOBRANCA_DELAY_MAX_429 = config('BRCOBRANCA_DELAY_MAX_429', default=8, cast=int)
# Timeout (s) do warm-up GET /api/health antes do lote de remessa. O 1º acesso após
# o sleep do Render free leva ~20-30s para acordar — daí o teto folgado de 90s.
BRCOBRANCA_HEALTH_TIMEOUT = config('BRCOBRANCA_HEALTH_TIMEOUT', default=90, cast=int)
# Backoff (s) entre tentativas da remessa ao receber status TRANSIENTE
# (429/502/503/504). Cobre a janela de cold start do Render free (~30s): a soma
# (5+10+20+30 ≈ 65s) dá tempo para o serviço acordar antes de desistir.
BRCOBRANCA_BACKOFF_COLD_START = [5, 10, 20, 30]
# Pacing entre chamadas individuais de geração de boleto (ms) — reduz burst no Render free tier
BRCOBRANCA_INTER_BOLETO_DELAY_MS = config('BRCOBRANCA_INTER_BOLETO_DELAY_MS', default=100, cast=int)
# Boletos por chamada no lote POST /api/boleto/multi — o gateway cobranca-api
# aceita até 200 por requisição (geração em massa da tela Boletos do Mês)
BOLETO_MULTI_TAMANHO_LOTE = config('BOLETO_MULTI_TAMANHO_LOTE', default=200, cast=int)

# Menus (4ª revisão de UX, P4): modelo padrão no computador para quem ainda
# não escolheu em "Minha conta → Aparência". True = menu lateral; False = menu
# superior. A escolha de cada usuário (perfil) sempre prevalece.
MENU_LATERAL_PADRAO = config('MENU_LATERAL_PADRAO', default=True, cast=bool)
# Cooldown (s) entre o último burst de geração de boletos e o POST de remessa (0 desativa)
BRCOBRANCA_REMESSA_COOLDOWN_S = config('BRCOBRANCA_REMESSA_COOLDOWN_S', default=5, cast=int)
# Tempo médio (s) de resposta da API por boleto — usado só na estimativa visual de progresso
BRCOBRANCA_TEMPO_API_BOLETO_S = config('BRCOBRANCA_TEMPO_API_BOLETO_S', default=1.8, cast=float)
# Tempo máximo de espera (segundos) para o serviço acordar no cold start (Free Tier Render ~90s)
BRCOBRANCA_COLD_START_WAIT = 120
# Modelo visual do boleto no Cobrança_API: 'moderno' (padrão do serviço), 'classico'
# ou 'carne' (só no lote). Vazio = padrão do serviço. Valor fora da lista (ex.: o
# antigo 'prawn' do BRCobrança) é ignorado — o serviço responderia 400.
BRCOBRANCA_TEMPLATE = config('BRCOBRANCA_TEMPLATE', default='')

# PIX Webhook — token compartilhado enviado pelo PSP no header Authorization: Bearer <token>
# Deixe vazio para desabilitar a validação (não recomendado em produção)
PIX_WEBHOOK_TOKEN = config('PIX_WEBHOOK_TOKEN', default='')

# Boleto-API gateway (cobrança registrada C6/Sicoob)
BOLETO_API_URL = config('BOLETO_API_URL', default='http://localhost:8001')
BOLETO_API_TIMEOUT = config('BOLETO_API_TIMEOUT', default=30, cast=int)
BOLETO_API_MAX_TENTATIVAS = config('BOLETO_API_MAX_TENTATIVAS', default=3, cast=int)
BOLETO_API_DELAY_INICIAL = config('BOLETO_API_DELAY_INICIAL', default=2, cast=int)
# Caminho do GET usado para acordar o Cobrança_API registrado (warm-up do
# portal). Vazio = a URL base (BOLETO_API_URL).
BOLETO_API_HEALTH_PATH = config('BOLETO_API_HEALTH_PATH', default='')

# Warm-up do Cobrança_API (Render Free dorme após ~15 min sem tráfego e leva
# até ~1 min para acordar). Ao abrir o painel ou "Meus boletos" com algo a
# pagar, o portal dispara um GET em segundo plano para o motor das contas das
# parcelas (offline → BRCOBRANCA_URL/api/health; registrado →
# BOLETO_API_URL + BOLETO_API_HEALTH_PATH). No máximo um disparo por host a
# cada COBRANCA_API_AQUECIMENTO_JANELA segundos (cache compartilhado). Nunca
# bloqueia a página. Desligado nos testes.
COBRANCA_API_AQUECIMENTO = config('COBRANCA_API_AQUECIMENTO', default=not EM_TESTE, cast=bool)
COBRANCA_API_AQUECIMENTO_JANELA = config('COBRANCA_API_AQUECIMENTO_JANELA', default=240, cast=int)
COBRANCA_API_AQUECIMENTO_TIMEOUT = config('COBRANCA_API_AQUECIMENTO_TIMEOUT', default=10, cast=int)

# Segredo HMAC compartilhado entre Django e Boleto-API para assinar eventos push.
# Deve ser o mesmo valor em EVENT_WEBHOOK_SECRET no Boleto-API.
EVENT_WEBHOOK_SECRET = config('EVENT_WEBHOOK_SECRET', default='')

# 34.5 — Relatórios agendados e BI
# Token para o endpoint público de exportação para Power BI / Looker
BI_API_TOKEN = config('BI_API_TOKEN', default='')
# Destinatários dos relatórios automáticos por e-mail (separados por vírgula)
RELATORIO_INADIMPLENCIA_EMAILS = config('RELATORIO_INADIMPLENCIA_EMAILS', default='', cast=Csv())
RELATORIO_POSICAO_EMAILS = config('RELATORIO_POSICAO_EMAILS', default='', cast=Csv())

# 34.6 — PWA: Web Push (VAPID)
# Gere com: python -c "from py_vapid import Vapid; v=Vapid(); v.generate_keys(); print(v.public_key, v.private_key)"
VAPID_PUBLIC_KEY = config('VAPID_PUBLIC_KEY', default='')
VAPID_PRIVATE_KEY = config('VAPID_PRIVATE_KEY', default='')
VAPID_CLAIMS_EMAIL = config('VAPID_CLAIMS_EMAIL', default='admin@example.com')

# Portal do Comprador
# A confirmação do e-mail do cadastro no auto-cadastro é OBRIGATÓRIA: sem ela
# bastava saber CPF e e-mail para abrir a conta. A chave continua legível
# (Parâmetros do Sistema, .env), mas nenhum valor desliga mais a verificação.
PORTAL_EMAIL_VERIFICACAO = True
# Minutos sem uso até a sessão do comprador expirar (janela deslizante; ver
# portal_comprador/sessao.py). Não afeta a sessão da equipe.
PORTAL_SESSAO_INATIVIDADE_MIN = config('PORTAL_SESSAO_INATIVIDADE_MIN', default=30, cast=int)
# D39: simulador de antecipação do portal desativado — a rota responde 404. O
# código continua no portal para uso futuro; religar é uma decisão de negócio.
PORTAL_SIMULADOR_ATIVO = False

# Aplicação
# URL pública (sem barra final) usada nos links enviados por e-mail. Os links
# nunca usam o Host do pedido, exceto em DEBUG com SITE_URL vazio.
SITE_URL = config('SITE_URL', default='http://localhost:8000')

# IP do cliente (limites de tentativa, bloqueios e auditoria).
# 1) CLIENT_IP_HEADER: cabeçalho posto pela borda confiável, que o cliente não
#    consegue forjar (chave do request.META). No Render, que fica atrás da
#    Cloudflare, o padrão é HTTP_CF_CONNECTING_IP (a variável RENDER é definida
#    pela própria plataforma). Fora dela, vazio. Só configure um cabeçalho se a
#    borda o SOBRESCREVER sempre; senão ele pode ser forjado.
# 2) Sem esse cabeçalho: N-ésimo valor do X-Forwarded-For contado da DIREITA
#    (NUM_PROXIES = proxies confiáveis na frente da aplicação; os valores da
#    esquerda podem ser forjados). 0 = ignora o X-Forwarded-For.
# 3) Por último, REMOTE_ADDR.
CLIENT_IP_HEADER = config(
    'CLIENT_IP_HEADER',
    default='HTTP_CF_CONNECTING_IP' if os.environ.get('RENDER') else '',
)
NUM_PROXIES = config('NUM_PROXIES', default=1, cast=int)

# APIs BCB — Índices Econômicos
BCBAPI_URL = 'https://api.bcb.gov.br/dados/serie/bcdata.sgs.{}/dados'
IPCA_SERIE_ID = '433'
IGPM_SERIE_ID = '189'
SELIC_SERIE_ID = '432'

# IA — Anthropic / Claude API (H-01)
ANTHROPIC_API_KEY = config('ANTHROPIC_API_KEY', default='')

# IA — Google Gemini (Tier 0 gratuito; opcional — sem esta chave usa apenas Claude)
GEMINI_API_KEY = config('GEMINI_API_KEY', default='')

# Logging Configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
        'simple': {
            'format': '{levelname} {asctime} {message}',
            'style': '{',
        },
    },
    'filters': {
        'require_debug_false': {
            '()': 'django.utils.log.RequireDebugFalse',
        },
        'require_debug_true': {
            '()': 'django.utils.log.RequireDebugTrue',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'console_simple': {
            'class': 'logging.StreamHandler',
            'formatter': 'simple',
            'filters': ['require_debug_true'],
        },
        'mail_admins': {
            'level': 'ERROR',
            'class': 'django.utils.log.AdminEmailHandler',
            'filters': ['require_debug_false'],
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'WARNING',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console', 'mail_admins'],
            'level': 'ERROR',
            'propagate': False,
        },
        'django.security': {
            'handlers': ['console', 'mail_admins'],
            'level': 'ERROR',
            'propagate': False,
        },
        # App-level loggers
        'financeiro': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'contratos': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'core': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'notificacoes': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

# Sentry Configuration (opcional)
# Sem dados pessoais (send_default_pii=False) e com filtro dos nomes em
# português (senha, cpf, token...) — ver gestao_contrato/observabilidade.py.
if config('SENTRY_DSN', default=None):
    from gestao_contrato.observabilidade import iniciar_sentry
    iniciar_sentry(config('SENTRY_DSN'))

# Security Settings for Production
if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    # SECURE_CONTENT_TYPE_NOSNIFF e X_FRAME_OPTIONS já definidos globalmente (D-03)
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

    # CSRF Trusted Origins - Required for Django 4.x+ behind HTTPS proxy
    CSRF_TRUSTED_ORIGINS = config(
        'CSRF_TRUSTED_ORIGINS',
        default='https://*.onrender.com',
        cast=Csv()
    )
