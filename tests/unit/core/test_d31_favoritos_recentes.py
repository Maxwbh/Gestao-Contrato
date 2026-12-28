"""
D31 (HU-27) — recentes da busca ficam só no navegador, em chaves separadas por
usuário. Os favoritos passaram para o servidor, por usuário (4ª revisão de UX,
P2 — ver test_menus_revisao4_p2.py); a chave antiga do navegador só é lida
para levar os favoritos ao servidor uma vez.
"""
import re

import pytest
from django.urls import reverse

from tests.fixtures.factories import UserFactory

pytestmark = pytest.mark.django_db


def _uid_da_pagina(client, user):
    client.force_login(user)
    html = client.get(reverse('core:dashboard')).content.decode()
    m = re.search(r"var UID = '([^']*)';", html)
    assert m, 'identificador do usuário não encontrado no script da busca'
    assert "var K_FAV_ANTIGO = 'gc_nav_fav_' + UID, K_REC = 'gc_nav_rec_' + UID;" in html
    return m.group(1), html


def test_chaves_separadas_por_usuario(client):
    ana, bia = UserFactory(), UserFactory()
    uid_ana, _ = _uid_da_pagina(client, ana)
    client.logout()
    uid_bia, _ = _uid_da_pagina(client, bia)
    assert uid_ana == str(ana.pk) and uid_bia == str(bia.pk)
    assert uid_ana != uid_bia


def test_nada_alem_de_titulo_url_e_tipo_e_guardado(client):
    _, html = _uid_da_pagina(client, UserFactory())
    # só o necessário para reabrir o item (sem CPF, valores ou outros dados)
    assert 'function limpo(item) { return {url: item.url, titulo: item.titulo, tipo: item.tipo || \'tela\'}; }' in html
    # sair limpa as chaves neste navegador (regra em sair-limpa-navegacao.js)
    assert 'js/sair-limpa-navegacao.js' in html
    assert 'gcSaida.instalarLimpezaNaSaida(document' in html
