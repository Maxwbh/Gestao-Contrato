"""
HU-16 — Upload de retorno CNAB: isolamento de contas bancárias por imobiliária.
"""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from financeiro.models import ArquivoRetorno
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContaBancariaFactory,
    UserFactory,
)


@pytest.fixture
def cenario(db):
    acesso = AcessoUsuarioFactory(usuario=UserFactory())
    conta_propria = ContaBancariaFactory(imobiliaria=acesso.imobiliaria)
    conta_alheia = ContaBancariaFactory()
    return acesso.usuario, conta_propria, conta_alheia


@pytest.mark.django_db
class TestUploadRetornoTenant:

    def test_get_lista_apenas_contas_do_usuario(self, client, cenario):
        user, propria, alheia = cenario
        client.force_login(user)
        resp = client.get(reverse('financeiro:upload_retorno'))
        assert resp.status_code == 200
        ids = {c.pk for c in resp.context['contas_bancarias']}
        assert propria.pk in ids
        assert alheia.pk not in ids

    def test_post_com_conta_de_outro_tenant_retorna_404(self, client, cenario):
        user, _, alheia = cenario
        client.force_login(user)
        arquivo = SimpleUploadedFile('retorno.ret', b'0' * 240)
        resp = client.post(reverse('financeiro:upload_retorno'), {
            'conta_bancaria': str(alheia.pk), 'arquivo': arquivo,
        })
        assert resp.status_code == 404
        assert not ArquivoRetorno.objects.filter(conta_bancaria=alheia).exists()

    def test_post_com_conta_propria_aceito(self, client, cenario):
        user, propria, _ = cenario
        client.force_login(user)
        arquivo = SimpleUploadedFile('retorno.ret', b'0' * 240)
        resp = client.post(reverse('financeiro:upload_retorno'), {
            'conta_bancaria': str(propria.pk), 'arquivo': arquivo,
        })
        assert resp.status_code == 302
        assert ArquivoRetorno.objects.filter(conta_bancaria=propria).exists()
