"""
URLs do Portal do Comprador
"""
from django.urls import path
from . import views
from . import views_vinculos

app_name = 'portal_comprador'

urlpatterns = [
    # ==========================================================================
    # AUTENTICAÇÃO
    # ==========================================================================
    path('cadastro/', views.auto_cadastro, name='auto_cadastro'),
    path('login/', views.login_comprador, name='login'),
    path('logout/', views.logout_comprador, name='logout'),

    # Recuperação de senha
    path('esqueci-senha/', views.esqueci_senha, name='esqueci_senha'),
    path('redefinir-senha/<str:uidb64>/<str:token>/', views.redefinir_senha, name='redefinir_senha'),

    # Confirmação da conta (auto-cadastro) e da troca de e-mail
    path('verificar-email/<str:token>/', views.verificar_email, name='verificar_email'),
    path('reenviar-verificacao/', views.reenviar_verificacao, name='reenviar_verificacao'),
    path('confirmar-email/<str:token>/', views.confirmar_troca_email, name='confirmar_troca_email'),

    # ==========================================================================
    # DASHBOARD
    # ==========================================================================
    path('', views.dashboard, name='dashboard'),

    # ==========================================================================
    # CONTRATOS
    # ==========================================================================
    path('contratos/', views.meus_contratos, name='meus_contratos'),
    path('contratos/<int:contrato_id>/', views.detalhe_contrato, name='detalhe_contrato'),

    # D34: cadastros de outras imobiliárias com o mesmo CPF/CNPJ (vínculo verificado)
    path('cadastros/', views_vinculos.meus_cadastros, name='meus_cadastros'),
    path('cadastros/solicitar/', views_vinculos.solicitar_vinculo, name='solicitar_vinculo'),
    path('cadastros/<int:vinculo_id>/confirmar/', views_vinculos.confirmar_vinculo,
         name='confirmar_vinculo'),
    path('cadastros/<int:vinculo_id>/revogar/', views_vinculos.revogar_vinculo,
         name='revogar_vinculo'),

    # ==========================================================================
    # BOLETOS
    # ==========================================================================
    path('boletos/', views.meus_boletos, name='meus_boletos'),
    path('boletos/<int:parcela_id>/download/', views.download_boleto, name='download_boleto'),
    path('boletos/<int:parcela_id>/segunda-via/', views.download_segunda_via, name='download_segunda_via'),
    # D38: boleto da parcela em aberto que ainda não tem boleto
    path('boletos/<int:parcela_id>/gerar-boleto/', views.gerar_boleto_portal, name='gerar_boleto_portal'),
    path('boletos/<int:parcela_id>/visualizar/', views.visualizar_boleto, name='visualizar_boleto'),

    # ==========================================================================
    # DADOS PESSOAIS
    # ==========================================================================
    path('meus-dados/', views.meus_dados, name='meus_dados'),
    path('alterar-senha/', views.alterar_senha, name='alterar_senha'),

    # ==========================================================================
    # API
    # ==========================================================================
    path('api/contratos/<int:contrato_id>/parcelas/', views.api_parcelas_contrato, name='api_parcelas_contrato'),
    path('api/resumo-financeiro/', views.api_resumo_financeiro, name='api_resumo_financeiro'),

    # Fase 9 — APIs P2 do Portal do Comprador
    path('api/vencimentos/', views.api_portal_vencimentos, name='api_portal_vencimentos'),
    path('api/boletos/', views.api_portal_boletos, name='api_portal_boletos'),

    # 4-P3: segunda via e linha digitável
    path('api/boletos/<int:parcela_id>/segunda-via/', views.api_portal_segunda_via, name='api_portal_segunda_via'),
    path('api/boletos/<int:parcela_id>/link/', views.api_portal_link_publico, name='api_portal_link_publico'),
    path('api/boletos/<int:parcela_id>/linha-digitavel/', views.api_portal_linha_digitavel, name='api_portal_linha_digitavel'),

    # ==========================================================================
    # 34.4 P2 — Portal expandido (autoatendimento)
    # ==========================================================================
    path('boletos/<int:parcela_id>/comprovante/', views.upload_comprovante, name='upload_comprovante'),
    path('historico/', views.historico_unificado, name='historico_unificado'),
    # D39: desativado (404) enquanto settings.PORTAL_SIMULADOR_ATIVO for False
    path('contratos/<int:contrato_id>/simulador/', views.simulador_antecipacao_portal, name='simulador_antecipacao'),

    # ==========================================================================
    # 34.6 P3 — PWA: manifest, service worker, Web Push
    # ==========================================================================
    path('manifest.json', views.portal_manifest, name='manifest'),
    path('sw.js', views.portal_service_worker, name='service_worker'),
    path('api/push/subscribe/', views.api_push_subscribe, name='api_push_subscribe'),
    path('api/push/unsubscribe/', views.api_push_unsubscribe, name='api_push_unsubscribe'),

    # 35.5 — Linha do Tempo por Contrato
    path('contratos/<int:contrato_id>/timeline/', views.portal_timeline, name='portal_timeline'),
    path('contratos/<int:contrato_id>/timeline/pdf/', views.portal_timeline_pdf, name='portal_timeline_pdf'),
]
