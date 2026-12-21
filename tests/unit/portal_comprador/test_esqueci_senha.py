"""
HU-21 — Recuperação de senha do portal sem enumeração de documentos.

A resposta é a mesma exista ou não conta para o CPF/CNPJ (com ou sem e-mail);
o e-mail só é enviado quando a conta existe e tem e-mail cadastrado.
"""
import pytest
from django.contrib.messages import get_messages
from django.core import mail

from portal_comprador.models import AcessoComprador
from tests.fixtures.factories import CompradorFactory, UserFactory

URL = '/portal/esqueci-senha/'


def _post(client, documento):
    client.cookies.clear()  # isola as mensagens de cada requisição
    resp = client.post(URL, {'documento': documento})
    msgs = [str(m) for m in get_messages(resp.wsgi_request)]
    return resp, msgs


@pytest.mark.django_db
class TestEsqueciSenhaRespostaNeutra:
    def test_conta_existente_envia_email(self, client):
        comprador = CompradorFactory(cpf='123.456.789-01', email='comp@exemplo.com')
        AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=UserFactory())

        resp, _ = _post(client, '12345678901')

        assert resp.status_code == 302
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == ['comp@exemplo.com']

    def test_mesma_resposta_com_e_sem_conta(self, client):
        comprador = CompradorFactory(cpf='123.456.789-01', email='comp@exemplo.com')
        AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=UserFactory())
        CompradorFactory(cpf='222.333.444-55', email='')  # sem conta no portal
        sem_email = CompradorFactory(cpf='333.444.555-66', email='')
        AcessoComprador.objects.create(email_verificado=True, comprador=sem_email, usuario=UserFactory())

        respostas = [
            _post(client, doc)
            for doc in ('12345678901', '98765432100', '22233344455', '33344455566')
        ]

        status_url = {(r.status_code, r.get('Location')) for r, _ in respostas}
        mensagens = {tuple(m) for _, m in respostas}
        assert len(status_url) == 1, status_url
        assert len(mensagens) == 1, mensagens
        assert len(mail.outbox) == 1  # só a conta existente com e-mail

    def test_documento_inexistente_nao_envia_email(self, client):
        resp, msgs = _post(client, '98765432100')

        assert resp.status_code == 302
        assert mail.outbox == []
        assert msgs
