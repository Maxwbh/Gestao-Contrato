"""
Revisão do portal do comprador — telas, acessibilidade, sessão e service worker
(itens 11 e 22 e os P2 "Telas", "Acessibilidade" e "Conta e sessão").

- Service worker: só estáticos e a página offline no cache; nada de /portal/
  dinâmico; versão nova apaga os caches antigos; logout com Clear-Site-Data.
- Login: ``?next=`` só para telas do portal deste site; telas protegidas
  mandam para a entrada com ``next``.
- Sessão do comprador expira após inatividade (janela deslizante); a da
  equipe não muda.
- Barra inferior e "Sair" só para quem entrou; rodapé sem versão/código.
- Ajuda de senha a partir dos validadores; erros um por linha.
- 404/500 da marca; títulos "… — Portal do Comprador"; um <h1> por tela;
  labels com for/id; ícones com aria-hidden; percentuais no formato pt-BR.
"""
import re
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.template import Context, Engine
from django.template.loader import get_template
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.templatetags.format_filters import percentual
from portal_comprador import sessao
from portal_comprador.forms import (
    AlterarSenhaCompradorForm, AutoCadastroForm, RedefinirSenhaForm, tamanho_minimo_senha,
)
from portal_comprador.models import AcessoComprador
from tests.fixtures.factories import (
    CompradorFactory, ContratoFactory, ReajusteFactory, UserFactory,
)

pytestmark = pytest.mark.django_db

SENHA = 'SenhaForte@123'
LOGIN = '/portal/login/'
SW = Path(settings.BASE_DIR, 'static', 'js', 'portal-sw.js')


def _conta(senha=SENHA):
    comprador = CompradorFactory()
    contrato = ContratoFactory(comprador=comprador)
    documento = re.sub(r'\D', '', comprador.cpf)
    user = UserFactory(username=f'comprador_{documento}', password=senha)
    AcessoComprador.objects.create(comprador=comprador, usuario=user, email_verificado=True)
    return comprador, contrato, documento, user


def _entrar(client, documento, next_url=None, via_post=False):
    url = LOGIN
    dados = {'documento': documento, 'senha': SENHA}
    if next_url is not None and via_post:
        dados['next'] = next_url
    elif next_url is not None:
        url = f'{LOGIN}?next={next_url}'
    return client.post(url, dados)


@pytest.fixture
def conta():
    return _conta()


@pytest.fixture
def logado(client, conta):
    _comprador, _contrato, documento, _user = conta
    resp = _entrar(client, documento)
    assert resp.status_code == 302
    return client


# =============================================================================
# Item 11 — service worker
# =============================================================================

class TestServiceWorker:
    def _fonte(self):
        return SW.read_text(encoding='utf-8')

    def test_nao_precarrega_paginas_do_portal(self):
        fonte = self._fonte()
        lista = re.search(r'ASSETS_TO_CACHE\s*=\s*\[(.*?)\];', fonte, re.S).group(1)
        assert "'/portal/" not in lista
        for item in re.findall(r"'([^']+)'", lista):
            assert item.startswith('/static/'), item

    def test_so_guarda_estaticos_e_navegacao_e_network_only(self):
        fonte = self._fonte()
        # Uma única gravação no cache, dentro do ramo de estáticos
        assert fonte.count('.put(') == 1
        ramo_estatico = fonte.split('if (ehEstatico(url))', 1)[1].split('return;', 1)[0]
        assert '.put(' in ramo_estatico
        assert "url.pathname.startsWith('/static/')" in fonte
        # Navegação no portal: rede; sem rede, só a página offline genérica
        assert 'OFFLINE_URL' in fonte and "'/static/portal/offline.html'" in fonte

    def test_versao_nova_apaga_caches_antigos(self):
        fonte = self._fonte()
        assert "portal-gc-v1'" not in fonte
        assert re.search(r"const VERSAO = 'v\d+'", fonte)
        ativacao = fonte.split("addEventListener('activate'", 1)[1].split('});', 1)[0]
        assert 'limparCaches(CACHE_NAME)' in ativacao

    def test_mensagem_de_limpeza_na_saida(self):
        assert "'limpar-cache'" in self._fonte()

    def test_pagina_offline_existe_e_nao_tem_dado_pessoal(self):
        html = Path(settings.BASE_DIR, 'static', 'portal', 'offline.html').read_text(encoding='utf-8')
        assert '<h1>' in html and 'Sem conexão' in html
        assert '{{' not in html and '{%' not in html

    def test_view_serve_a_versao_nova(self):
        resp = Client().get(reverse('portal_comprador:service_worker'))
        assert resp.status_code == 200
        assert b'portal-gc-estaticos-' in resp.content

    def test_logout_pede_limpeza_do_navegador(self, logado):
        resp = logado.post(reverse('portal_comprador:logout'))
        assert resp.status_code == 302
        assert resp['Clear-Site-Data'] == '"cache", "storage"'

    def test_logout_por_get_nao_limpa_nem_sai(self, logado):
        resp = logado.get(reverse('portal_comprador:logout'))
        assert 'Clear-Site-Data' not in resp
        assert logado.get('/portal/').status_code == 200

    def test_paginas_tem_saida_que_limpa_o_cache(self, logado):
        html = logado.get('/portal/').content.decode()
        assert 'data-portal-sair' in html
        assert "tipo: 'limpar-cache'" in html


# =============================================================================
# Item 22 — login com ?next=
# =============================================================================

class TestNextNoLogin:
    def test_next_do_portal_e_respeitado(self, client, conta):
        _c, contrato, documento, _u = conta
        destino = f'/portal/contratos/{contrato.pk}/'
        resp = _entrar(client, documento, destino)
        assert resp.status_code == 302 and resp.url == destino

    def test_next_com_query_string(self, client, conta):
        documento = conta[2]
        resp = _entrar(client, documento, via_post=True, next_url='/portal/boletos/?status=vencidos')
        assert resp.url == '/portal/boletos/?status=vencidos'

    @pytest.mark.parametrize('destino', [
        'https://site-externo.example/portal/', '//site-externo.example/portal/',
        'javascript:alert(1)', '/contratos/', '/admin/', '/portal/logout/',
        '/portal/api/resumo-financeiro/', '/\\site-externo.example/', '/portal//x',
        'http://testserver/portal/boletos/',
    ])
    def test_next_fora_do_portal_vai_ao_painel(self, client, conta, destino):
        resp = _entrar(client, conta[2], destino, via_post=True)
        assert resp.status_code == 302
        assert resp.url == reverse('portal_comprador:dashboard')

    def test_formulario_leva_o_next_valido(self, client):
        html = client.get(f'{LOGIN}?next=/portal/boletos/').content.decode()
        assert 'name="next" value="/portal/boletos/"' in html
        html = client.get(f'{LOGIN}?next=https://externo.example/').content.decode()
        assert 'name="next"' not in html

    def test_ja_logado_vai_ao_next(self, logado):
        resp = logado.get(f'{LOGIN}?next=/portal/boletos/')
        assert resp.url == '/portal/boletos/'

    @pytest.mark.parametrize('caminho', [
        '/portal/', '/portal/boletos/', '/portal/contratos/', '/portal/meus-dados/',
        '/portal/historico/', '/portal/contratos/1/timeline/', '/portal/contratos/1/simulador/',
        '/portal/boletos/1/comprovante/',
    ])
    def test_tela_protegida_redireciona_com_next(self, client, caminho):
        resp = client.get(caminho)
        assert resp.status_code == 302
        assert resp.url.startswith(LOGIN + '?next=')
        assert caminho.replace('/', '%2F') in resp.url or caminho in resp.url

    def test_ciclo_completo_link_de_email(self, client, conta):
        _c, contrato, documento, _u = conta
        destino = f'/portal/contratos/{contrato.pk}/'
        resp = client.get(destino)
        resp = client.post(resp.url, {'documento': documento, 'senha': SENHA})
        assert resp.url == destino
        assert client.get(destino).status_code == 200


# =============================================================================
# Conta e sessão — expiração por inatividade
# =============================================================================

class TestInatividade:
    def test_login_do_portal_marca_a_sessao_com_validade_curta(self, logado):
        s = logado.session
        assert s.get(sessao.MARCA_SESSAO) is True
        assert s.get_expiry_age() == settings.PORTAL_SESSAO_INATIVIDADE_MIN * 60
        assert settings.PORTAL_SESSAO_INATIVIDADE_MIN == 30

    def _envelhecer(self, client, segundos):
        s = client.session
        s[sessao.CHAVE_ULTIMO_USO] = int(time.time()) - segundos
        s.save()

    def test_parado_alem_do_limite_sai(self, logado):
        self._envelhecer(logado, 31 * 60)
        resp = logado.get('/portal/boletos/')
        assert resp.status_code == 302
        assert resp.url.startswith(LOGIN + '?next=')
        resp = logado.get(resp.url)
        assert sessao.MENSAGEM_SESSAO_EXPIRADA in resp.content.decode()
        assert logado.get('/portal/').status_code == 302

    def test_uso_dentro_do_limite_desliza_a_janela(self, logado):
        self._envelhecer(logado, 29 * 60)
        assert logado.get('/portal/').status_code == 200
        ultimo = logado.session[sessao.CHAVE_ULTIMO_USO]
        assert int(time.time()) - ultimo < 5
        # e continua valendo por mais 29 min a partir de agora
        self._envelhecer(logado, 29 * 60)
        assert logado.get('/portal/').status_code == 200

    def test_nao_regrava_a_sessao_em_todo_pedido(self, logado):
        antes = int(time.time()) - 10
        s = logado.session
        s[sessao.CHAVE_ULTIMO_USO] = antes
        s.save()
        logado.get('/portal/')
        assert logado.session[sessao.CHAVE_ULTIMO_USO] == antes

    def test_limite_configuravel(self, logado, settings):
        settings.PORTAL_SESSAO_INATIVIDADE_MIN = 5
        self._envelhecer(logado, 6 * 60)
        assert logado.get('/portal/').status_code == 302

    def test_sessao_da_equipe_nao_e_afetada(self, client):
        user = UserFactory(username='equipe_sessao', password='SenhaEquipe@1')
        client.force_login(user)
        s = client.session
        s[sessao.CHAVE_ULTIMO_USO] = int(time.time()) - 10 * 3600
        s.save()
        assert sessao.MARCA_SESSAO not in client.session
        client.get('/accounts/login/')
        assert '_auth_user_id' in client.session
        assert client.session.get_expiry_age() == settings.SESSION_COOKIE_AGE


# =============================================================================
# Telas
# =============================================================================

class TestTelas:
    def test_barra_inferior_e_sair_escondidos_sem_login(self, client):
        html = client.get(LOGIN).content.decode()
        assert 'portal-bottom-nav' not in html.split('</style>')[-1]
        assert 'data-portal-sair' not in html

    def test_barra_inferior_e_sair_com_login(self, logado):
        html = logado.get('/portal/').content.decode()
        corpo = html.split('</style>')[-1]
        assert '<nav class="portal-bottom-nav"' in corpo
        assert re.search(r'<form method="post" action="/portal/logout/"[^>]*data-portal-sair', corpo)
        assert 'csrfmiddlewaretoken' in corpo

    def test_rodape_sem_versao_nem_codigo_da_pagina(self, logado, client):
        for html in (logado.get('/portal/').content.decode(), Client().get(LOGIN).content.decode()):
            assert 'Commit:' not in html
            assert not re.search(r'Página \d{4}', html)
            assert not re.search(r'>\s*v\d+\.\d+', html)

    def test_ajuda_de_senha_segue_os_validadores(self):
        assert tamanho_minimo_senha() == 8
        for form, campo in ((AutoCadastroForm(), 'senha'), (AlterarSenhaCompradorForm(), 'nova_senha'),
                            (RedefinirSenhaForm(), 'nova_senha')):
            assert 'Mínimo de 8 caracteres' in form.fields[campo].help_text
            assert '6 caracteres' not in form.fields[campo].help_text

    def test_ajuda_acompanha_a_configuracao(self, settings):
        settings.AUTH_PASSWORD_VALIDATORS = [{
            'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
            'OPTIONS': {'min_length': 12},
        }]
        from django.contrib.auth import password_validation
        password_validation.get_default_password_validators.cache_clear()
        try:
            assert 'Mínimo de 12 caracteres' in AutoCadastroForm().fields['senha'].help_text
        finally:
            password_validation.get_default_password_validators.cache_clear()

    def test_tela_de_cadastro_mostra_8(self, client):
        html = client.get('/portal/cadastro/').content.decode()
        assert 'Mínimo de 8 caracteres' in html
        assert '6 caracteres' not in html

    def test_erros_de_senha_um_por_linha(self, logado):
        resp = logado.post('/portal/alterar-senha/', {
            'senha_atual': SENHA, 'nova_senha': '1234', 'confirmar_senha': '1234'})
        html = resp.content.decode()
        lista = re.search(r'<ul class="portal-erros"[^>]*>(.*?)</ul>', html, re.S)
        assert lista, html
        itens = re.findall(r'<li>(.*?)</li>', lista.group(1))
        assert len(itens) >= 2  # curta e só números: cada erro numa linha

    def test_meus_dados_avisa_qual_cadastro_esta_sendo_editado(self, logado, conta):
        _c, contrato, _d, _u = conta
        html = logado.get('/portal/meus-dados/').content.decode()
        assert 'Você está editando o cadastro principal da sua conta' in html
        assert contrato.imobiliaria.nome in html


class TestPercentuais:
    def test_formato_unico(self):
        assert percentual(Decimal('23.1980')) == '23,20%'
        assert percentual(Decimal('5')) == '5,00%'

    def test_linha_do_tempo_e_historico_no_mesmo_formato(self, logado, conta):
        _c, contrato, _d, _u = conta
        ReajusteFactory(
            contrato=contrato, data_reajuste=timezone.localdate() - timedelta(days=10),
            indice_tipo='IPCA', percentual=Decimal('23.1980'),
            parcela_inicial=1, parcela_final=12, aplicado=True,
            data_aplicacao=timezone.now() - timedelta(days=10),
        )
        tl = logado.get(f'/portal/contratos/{contrato.pk}/timeline/').content.decode()
        hist = logado.get('/portal/historico/').content.decode()
        assert '23,20%' in tl and '23,20%' in hist
        assert '+23.20%' not in tl and '23,1980%' not in hist


# =============================================================================
# 404 / 500
# =============================================================================

class TestPaginasDeErro:
    def test_404_da_marca_no_portal(self, client):
        resp = client.get('/portal/nao-existe/')
        assert resp.status_code == 404
        html = resp.content.decode()
        assert '<h1>Página não encontrada</h1>' in html
        assert '— Portal do Comprador</title>' in html

    def test_404_fora_do_portal(self, client):
        html = client.get('/nao-existe-mesmo/').content.decode()
        assert 'Página não encontrada' in html and 'href="/portal/"' in html

    def test_500_renderiza_sem_contexto(self):
        # Como o handler500 do Django: template sem request nem context processors.
        html = get_template('500.html').render({})
        assert '<h1>Algo deu errado do nosso lado</h1>' in html
        assert 'href="/portal/"' in html

    def test_500_nao_depende_de_tags_que_tocam_banco_ou_static(self):
        fonte = Path(settings.BASE_DIR, 'templates', '500.html').read_text(encoding='utf-8')
        for proibido in ('{% load', '{% url', '{% static', '{{ request', '{% extends', '{% include'):
            assert proibido not in fonte
        Engine().from_string(fonte).render(Context())

    def test_handler_500_usa_o_template(self):
        from django.views.defaults import server_error
        from django.test import RequestFactory
        resp = server_error(RequestFactory().get('/'))
        assert resp.status_code == 500
        assert 'Algo deu errado do nosso lado' in resp.content.decode()


# =============================================================================
# Acessibilidade
# =============================================================================

def _telas(contrato, parcela):
    return [
        ('/portal/', 'Início'),
        ('/portal/contratos/', 'Meus Contratos'),
        (f'/portal/contratos/{contrato.pk}/', f'Contrato {contrato.numero_contrato}'),
        (f'/portal/contratos/{contrato.pk}/timeline/', 'Linha do tempo'),
        (f'/portal/contratos/{contrato.pk}/simulador/', 'Simulador de antecipação'),
        ('/portal/boletos/', 'Meus Boletos'),
        ('/portal/historico/', 'Histórico'),
        ('/portal/meus-dados/', 'Meus Dados'),
        ('/portal/alterar-senha/', 'Alterar senha'),
        (f'/portal/boletos/{parcela.pk}/comprovante/', 'Enviar comprovante'),
    ]


TELAS_PUBLICAS = [
    (LOGIN, 'Entrar'), ('/portal/cadastro/', 'Criar conta'),
    ('/portal/esqueci-senha/', 'Esqueci minha senha'),
]


def _corpo(html):
    return html.split('<body', 1)[1]


class TestAcessibilidade:
    def _todas(self, logado, conta):
        _c, contrato, _d, _u = conta
        parcela = contrato.parcelas.order_by('numero_parcela').first()
        parcela.data_vencimento = timezone.localdate() - timedelta(days=2)
        parcela.save()
        paginas = []
        for url, titulo in _telas(contrato, parcela):
            resp = logado.get(url)
            assert resp.status_code == 200, url
            paginas.append((url, titulo, resp.content.decode()))
        anon = Client()
        for url, titulo in TELAS_PUBLICAS:
            resp = anon.get(url)
            assert resp.status_code == 200, url
            paginas.append((url, titulo, resp.content.decode()))
        return paginas

    def test_titulo_especifico_por_tela(self, logado, conta):
        for url, titulo, html in self._todas(logado, conta):
            t = re.search(r'<title>(.*?)</title>', html, re.S).group(1).strip()
            assert t.endswith('— Portal do Comprador'), (url, t)
            assert t.startswith(titulo), (url, t)
            assert 'Gestão de Contratos' not in t

    def test_um_h1_por_tela(self, logado, conta):
        for url, _t, html in self._todas(logado, conta):
            assert len(re.findall(r'<h1[\s>]', html)) == 1, url

    def test_labels_associados(self, logado, conta):
        for url, _t, html in self._todas(logado, conta):
            corpo = _corpo(html)
            for label in re.findall(r'<label\b[^>]*>', corpo):
                m = re.search(r'\bfor="([^"]+)"', label)
                assert m, (url, label)
                assert f'id="{m.group(1)}"' in corpo, (url, m.group(1))

    def test_icones_escondidos_do_leitor_de_tela(self, logado, conta):
        for url, _t, html in self._todas(logado, conta):
            corpo = _corpo(html)
            icones = re.findall(r'<(?:i|span)\b[^>]*class="(?:fa[srb]? |material-icons)[^"]*"[^>]*>', corpo)
            for icone in icones:
                assert 'aria-hidden="true"' in icone, (url, icone)

    def test_botao_so_com_icone_tem_nome(self, logado):
        html = logado.get('/portal/alterar-senha/').content.decode()
        for botao in re.findall(r'<button\b[^>]*onclick="toggleSenha[^>]*>', html):
            assert 'aria-label="Mostrar senha"' in botao

    def test_barra_inferior_marca_tela_atual_e_tem_alvo_de_toque(self, logado):
        html = logado.get('/portal/boletos/').content.decode()
        assert 'aria-label="Menu do portal"' in html
        assert "setAttribute('aria-current', 'page')" in html
        assert 'min-height: 44px' in html and 'min-height: 44px; min-width: 44px' in html
