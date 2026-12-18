"""
URL configuration for gestao_contrato project.

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth import views as auth_views

from accounts.forms import PasswordResetEquipeForm
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView, SpectacularRedocView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('accounts.urls')),
    # "Esqueci a senha" da equipe: não atende contas do Portal do Comprador
    # (essas usam /portal/esqueci-senha/, com o e-mail do cadastro).
    path('accounts/password_reset/',
         auth_views.PasswordResetView.as_view(form_class=PasswordResetEquipeForm),
         name='password_reset'),
    # HU-28: fluxo de definição/reset de senha (convite por e-mail e "esqueci a senha").
    # Depois de accounts.urls para não sobrescrever accounts:login/logout.
    path('accounts/', include('django.contrib.auth.urls')),
    path('', include('core.urls')),
    path('contratos/', include('contratos.urls')),
    path('financeiro/', include('financeiro.urls')),
    path('notificacoes/', include('notificacoes.urls')),

    # Link público de boleto — sem autenticação, URL opaca via UUID
    path('b/', include('financeiro.public_urls')),

    # Portal do Comprador - Acesso para compradores via CPF/CNPJ
    path('portal/', include('portal_comprador.urls')),
    # D34: validação, pela imobiliária, dos vínculos de cadastro do portal
    path('gestao/vinculos-portal/', include('portal_comprador.urls_gestao')),

    # API Documentation (Swagger/OpenAPI)
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/docs/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
]

# Configuração para servir arquivos estáticos e de mídia em desenvolvimento
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

# Customização do Admin
admin.site.site_header = "Gestão de Contratos - M&S do Brasil"
admin.site.site_title = "Gestão de Contratos"
admin.site.index_title = "Painel Administrativo"
