/**
 * 34.6.2 — Service Worker do Portal do Comprador
 *
 * Revisão do portal (item 11): o cache guarda SÓ arquivos estáticos (CSS, JS,
 * fontes, ícones e imagens em /static/) e a página "sem conexão". Nenhuma
 * página, JSON ou PDF do comprador vai para o cache: tudo o que é dinâmico em
 * /portal/ segue direto para a rede (network-only). Sem rede, uma navegação
 * mostra a página offline genérica, sem dado pessoal.
 *
 * Na saída do portal a página pede a limpeza (mensagem 'limpar-cache') e a
 * resposta do logout traz Clear-Site-Data; a troca de versão abaixo apaga, na
 * ativação, os caches das versões anteriores (que guardavam páginas).
 */

const VERSAO = 'v2';
const CACHE_NAME = 'portal-gc-estaticos-' + VERSAO;
const OFFLINE_URL = '/static/portal/offline.html';

const ASSETS_TO_CACHE = [
    OFFLINE_URL,
    '/static/vendor/materialize/css/materialize.min.css',
    '/static/css/ms-tokens.css',
    '/static/vendor/material-icons/material-icons.css',
    '/static/vendor/fontawesome/css/all.min.css',
    '/static/vendor/materialize/js/materialize.min.js',
    '/static/img/icon-192.png',
];

// Tipos de arquivo estático que podem ir para o cache.
const EXTENSOES_ESTATICAS = /\.(css|js|mjs|woff2?|ttf|otf|eot|svg|png|jpe?g|gif|webp|ico)$/i;

function ehEstatico(url) {
    return url.origin === self.location.origin
        && url.pathname.startsWith('/static/')
        && EXTENSOES_ESTATICAS.test(url.pathname);
}

function limparCaches(manter) {
    return caches.keys().then(keys =>
        Promise.all(keys.filter(k => k !== manter).map(k => caches.delete(k)))
    );
}

// Install: pré-carrega os estáticos e a página offline
self.addEventListener('install', event => {
    event.waitUntil(
        caches.open(CACHE_NAME).then(cache => cache.addAll(ASSETS_TO_CACHE)).catch(() => {})
    );
    self.skipWaiting();
});

// Activate: apaga os caches das versões anteriores (inclusive os que tinham páginas)
self.addEventListener('activate', event => {
    event.waitUntil(limparCaches(CACHE_NAME).then(() => self.clients.claim()));
});

// Mensagem da página: na saída do portal, apaga todo o cache do service worker
self.addEventListener('message', event => {
    const tipo = event.data && event.data.tipo;
    if (tipo === 'limpar-cache') {
        event.waitUntil(limparCaches(null));
    }
});

// Fetch
self.addEventListener('fetch', event => {
    const { request } = event;
    if (request.method !== 'GET') return;
    const url = new URL(request.url);

    // Estáticos — cache-first (só respostas completas e "básicas" da própria origem)
    if (ehEstatico(url)) {
        event.respondWith(
            caches.match(request).then(cached => cached || fetch(request).then(resp => {
                if (resp.ok && resp.status === 200 && resp.type === 'basic') {
                    const clone = resp.clone();
                    caches.open(CACHE_NAME).then(c => c.put(request, clone));
                }
                return resp;
            }))
        );
        return;
    }

    // Navegação no portal — network-only; sem rede, página offline genérica.
    // Nada desta resposta é guardado.
    if (request.mode === 'navigate' && url.origin === self.location.origin
            && url.pathname.startsWith('/portal/')) {
        event.respondWith(
            fetch(request).catch(() =>
                caches.match(OFFLINE_URL).then(r => r || Response.error())
            )
        );
        return;
    }

    // Todo o resto (JSON, PDF, APIs): o navegador segue para a rede, sem cache do SW.
});

// Push: exibe notificação recebida do servidor
self.addEventListener('push', event => {
    let data = {};
    try { data = event.data ? event.data.json() : {}; } catch (e) {}

    const titulo = data.titulo || 'Portal do Comprador';
    const corpo  = data.corpo  || 'Você tem uma nova notificação.';
    const url    = data.url    || '/portal/';
    const icone  = data.icone  || '/static/img/icon-192.png';

    event.waitUntil(
        self.registration.showNotification(titulo, {
            body: corpo,
            icon: icone,
            badge: icone,
            data: { url },
        })
    );
});

// Notification click: abre/foca a aba do portal
self.addEventListener('notificationclick', event => {
    event.notification.close();
    const destino = event.notification.data?.url || '/portal/';
    event.waitUntil(
        clients.matchAll({ type: 'window', includeUncontrolled: true }).then(clientList => {
            for (const client of clientList) {
                if (client.url.includes('/portal/') && 'focus' in client) {
                    client.navigate(destino);
                    return client.focus();
                }
            }
            return clients.openWindow(destino);
        })
    );
});
