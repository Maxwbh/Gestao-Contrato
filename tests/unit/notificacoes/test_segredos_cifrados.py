"""
ROADMAP §38 C-10 — senha do SMTP e segredos do WhatsApp cifrados no banco.
O código continua lendo o texto claro; o banco guarda só o token Fernet; os
segredos nunca voltam à tela. Dados fictícios.
"""
import importlib

import pytest
from django.db import connection

from core.fields import SegredoCifradoField, eh_cifrado
from notificacoes.models import ConfiguracaoEmail, ConfiguracaoWhatsApp

pytestmark = pytest.mark.django_db

SEGREDOS_WA = ('auth_token', 'api_key', 'client_token', 'meta_access_token')


def _bruto(model, pk, campo):
    tabela = model._meta.db_table
    with connection.cursor() as cur:
        cur.execute(f'SELECT "{campo}" FROM "{tabela}" WHERE id = %s', [pk])
        return cur.fetchone()[0]


def _email(**kw):
    base = dict(nome='SMTP fictício', host='smtp.exemplo.invalid', porta=587,
                usuario='remetente@exemplo.invalid', senha='senha-ficticia-smtp',
                email_remetente='remetente@exemplo.invalid')
    base.update(kw)
    return ConfiguracaoEmail.objects.create(**base)


def _whatsapp(**kw):
    base = dict(nome='WhatsApp fictício', provedor='EVOLUTION', api_url='https://wa.exemplo.invalid',
                instancia='inst-ficticia', auth_token='token-ficticio-twilio',
                api_key='chave-ficticia-api', client_token='client-ficticio',
                meta_access_token='meta-ficticio')
    base.update(kw)
    return ConfiguracaoWhatsApp.objects.create(**base)


def test_campos_segredo_usam_o_campo_cifrado():
    assert isinstance(ConfiguracaoEmail._meta.get_field('senha'), SegredoCifradoField)
    for nome in SEGREDOS_WA:
        assert isinstance(ConfiguracaoWhatsApp._meta.get_field(nome), SegredoCifradoField)


def test_senha_smtp_cifrada_no_banco_e_clara_ao_ler():
    c = _email()
    bruto = _bruto(ConfiguracaoEmail, c.pk, 'senha')
    assert bruto != 'senha-ficticia-smtp' and eh_cifrado(bruto)
    assert 'senha-ficticia-smtp' not in bruto
    assert ConfiguracaoEmail.objects.get(pk=c.pk).senha == 'senha-ficticia-smtp'


def test_segredos_whatsapp_cifrados_no_banco_e_claros_ao_ler():
    c = _whatsapp()
    lido = ConfiguracaoWhatsApp.objects.get(pk=c.pk)
    for nome in SEGREDOS_WA:
        bruto = _bruto(ConfiguracaoWhatsApp, c.pk, nome)
        assert eh_cifrado(bruto), nome
        assert getattr(lido, nome) == getattr(c, nome)


def test_vazio_continua_vazio_e_resalvar_nao_cifra_duas_vezes():
    c = _whatsapp(client_token='', meta_access_token='')
    assert _bruto(ConfiguracaoWhatsApp, c.pk, 'client_token') == ''
    c = ConfiguracaoWhatsApp.objects.get(pk=c.pk)
    c.save()
    c.save()
    assert ConfiguracaoWhatsApp.objects.get(pk=c.pk).api_key == 'chave-ficticia-api'


def test_valor_legado_em_texto_claro_e_lido_e_a_migracao_cifra():
    c = _email()
    w = _whatsapp()
    # Como estava antes da migração: texto claro no banco.
    with connection.cursor() as cur:
        cur.execute(f'UPDATE "{ConfiguracaoEmail._meta.db_table}" SET senha = %s WHERE id = %s',
                    ['legado-ficticio', c.pk])
        cur.execute(f'UPDATE "{ConfiguracaoWhatsApp._meta.db_table}" SET api_key = %s WHERE id = %s',
                    ['legado-wa', w.pk])
    assert ConfiguracaoEmail.objects.get(pk=c.pk).senha == 'legado-ficticio'

    from django.apps import apps
    mig = importlib.import_module('notificacoes.migrations.0024_segredos_cifrados')
    mig.cifrar(apps, None)
    assert eh_cifrado(_bruto(ConfiguracaoEmail, c.pk, 'senha'))
    assert eh_cifrado(_bruto(ConfiguracaoWhatsApp, w.pk, 'api_key'))
    assert ConfiguracaoEmail.objects.get(pk=c.pk).senha == 'legado-ficticio'
    assert ConfiguracaoWhatsApp.objects.get(pk=w.pk).api_key == 'legado-wa'

    # Volta da migração: texto claro de novo no banco.
    mig.decifrar(apps, connection.schema_editor())
    assert _bruto(ConfiguracaoEmail, c.pk, 'senha') == 'legado-ficticio'
    assert _bruto(ConfiguracaoWhatsApp, w.pk, 'api_key') == 'legado-wa'


def test_formulario_do_campo_nunca_devolve_o_segredo():
    from django import forms
    campo = ConfiguracaoEmail._meta.get_field('senha').formfield()
    assert isinstance(campo.widget, forms.PasswordInput)
    assert 'senha-ficticia' not in campo.widget.render('senha', 'senha-ficticia-smtp')


def test_admin_nao_mostra_e_mantem_segredo_em_branco(client, django_user_model):
    c = _whatsapp()
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    url = f'/admin/notificacoes/configuracaowhatsapp/{c.pk}/change/'
    html = client.get(url).content.decode()
    for nome in SEGREDOS_WA:
        assert getattr(c, nome) not in html, nome

    r = client.post(url, {
        'nome': 'WhatsApp fictício', 'provedor': 'EVOLUTION', 'ativo': 'on',
        'account_sid': '', 'auth_token': '', 'numero_remetente': '',
        'api_url': 'https://wa.exemplo.invalid', 'api_key': '', 'instancia': 'inst-ficticia',
        'client_token': 'client-novo', 'modo_evolution': 'BAILEYS', 'phone_number_id': '',
        'meta_access_token': '',
    })
    assert r.status_code == 302, r.content.decode()[:2000]
    c.refresh_from_db()
    assert c.api_key == 'chave-ficticia-api'       # em branco: manteve
    assert c.auth_token == 'token-ficticio-twilio'
    assert c.client_token == 'client-novo'          # preenchido: trocou
    assert eh_cifrado(_bruto(ConfiguracaoWhatsApp, c.pk, 'client_token'))
