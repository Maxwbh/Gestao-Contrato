"""
D34: tratamento, pela imobiliária, dos vínculos do portal com os cadastros de
comprador do seu escopo (tela interna; o comprador do portal não chega aqui).
"""
from django.urls import path

from . import views_vinculos

app_name = 'portal_gestao'

urlpatterns = [
    path('', views_vinculos.gestao_vinculos, name='vinculos'),
    path('<int:vinculo_id>/<str:acao>/', views_vinculos.gestao_decidir_vinculo,
         name='decidir_vinculo'),
]
