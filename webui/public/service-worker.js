import { receiveShare } from './assets/chat-shared-content.js';
import { noticeContent } from './assets/notice-content.js';

self.addEventListener('push', (event) => {
    let item;
    try { item = event.data?.json(); } catch { /* Uma entrega sem conteúdo ainda precisa ser visível. */ }
    const notice = noticeContent(item);
    const title = notice && typeof item.title === 'string' && item.title.trim() ? item.title.slice(0, 80) : 'Onmyōji';
    event.waitUntil(self.registration.showNotification(title, {
        body: notice?.text ?? 'Há uma nova notificação no portal.',
        icon: '/assets/pwa-icon-192.png',
        tag: notice ? 'onmyoji-' + item.id : 'onmyoji-notice',
        data: notice ? { id: item.id, kind: item.kind, conversation: item.conversation } : null,
    }));
});

self.addEventListener('notificationclick', (event) => {
    event.notification.close();
    const href = noticeContent(event.notification.data)?.href ?? '';
    // Abrir o destino autenticado sem navegar uma aba que pode ter um rascunho em edição.
    event.waitUntil(self.clients.openWindow(new URL('/' + href, self.location.origin).href));
});

// O navegador também encerra a inscrição se a saída coincidir com uma parada do Gateway.
self.addEventListener('message', (event) => {
    if (event.data?.type !== 'onmyoji:logout' || !event.source?.url) return;
    const page = new URL(event.source.url);
    if (page.origin !== self.location.origin || !['/', '/index.php'].includes(page.pathname)) return;
    event.waitUntil(Promise.allSettled([
        self.registration.pushManager?.getSubscription().then(subscription => subscription?.unsubscribe()),
        self.registration.getNotifications?.().then(items => items.forEach(item => {
            if (item.tag.startsWith('onmyoji-')) item.close();
        })),
    ]));
});

const offlineCachePrefix = 'onmyoji-pwa-offline-';
const offlineCache = `${offlineCachePrefix}v3-${offlineRevision}`;
const offlinePage = '/offline.html';
const assetsCachePrefix = 'onmyoji-pwa-assets-';
const assetsCache = `${assetsCachePrefix}v1`;
const maxCachedAssets = 180;

function assetRevision(url, destination) {
    const brand = /^\/assets\/brand\/([a-f0-9]{64})\.(css|png)$/.exec(url.pathname);
    if (brand && !url.search && destination === (brand[2] === 'png' ? 'image' : 'style')) return brand[1];
    if ((destination === 'style' && /^\/assets\/[a-z0-9][a-z0-9_-]*\.css$/.test(url.pathname))
        || (destination === 'script' && /^\/assets\/[a-z0-9][a-z0-9_-]*\.js$/.test(url.pathname))) {
        return /^\?v=([a-f0-9]{16})$/.exec(url.search)?.[1];
    }
}

async function cacheAsset(event, revision) {
    const { request } = event;
    let cache;
    try {
        cache = await caches.open(assetsCache);
        const cached = await cache.match(request);
        if (cached) return cached;
    } catch { /* A entrega do arquivo continua se o cache do navegador estiver indisponível. */ }
    const response = await fetch(request);
    if (cache && response.status === 200 && !response.redirected && response.type === 'basic'
        && response.headers.get('X-Onmyoji-Asset-Revision') === revision) {
        const copy = response.clone();
        event.waitUntil((async () => {
            const keys = await cache.keys();
            await Promise.all(keys.slice(0, Math.max(0, keys.length - maxCachedAssets + 1)).map(key => cache.delete(key)));
            await cache.put(request, copy);
        })().catch(() => {}));
    }
    return response;
}

self.addEventListener('install', (event) => {
    event.waitUntil((async () => {
        const response = await fetch(offlinePage, { cache: 'no-store', credentials: 'omit', redirect: 'error' });
        if (!response.ok || response.headers.get('X-Onmyoji-Offline-Revision') !== offlineRevision) {
            throw new Error('A página offline mudou durante a atualização.');
        }
        const cache = await caches.open(offlineCache);
        await cache.put(offlinePage, response);
        await self.skipWaiting();
    })());
});

self.addEventListener('activate', (event) => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        await Promise.all(names
            .filter((name) => (name.startsWith(offlineCachePrefix) && name !== offlineCache)
                || (name.startsWith(assetsCachePrefix) && name !== assetsCache))
            .map((name) => caches.delete(name)));
        await self.clients.claim();
    })());
});

self.addEventListener('fetch', (event) => {
    const { request } = event;
    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return;
    const revision = request.method === 'GET' && assetRevision(url, request.destination);
    if (revision) {
        event.respondWith(cacheAsset(event, revision));
        return;
    }
    if (request.mode !== 'navigate' || request.destination !== 'document') return;
    if (request.method === 'POST' && url.pathname === '/share-target') {
        event.respondWith(receiveShare(request, url.origin));
        return;
    }
    if (request.method !== 'GET' || !['/', '/index.php'].includes(url.pathname)
        || url.searchParams.has('asset') || url.searchParams.has('api')) return;

    event.respondWith((async () => {
        let network;
        try {
            network = await fetch(request);
            if (![502, 503, 504, 520, 521, 522, 523, 524].includes(network.status)) return network;
        } catch { /* Sem resposta da origem, usa a página offline. */ }
        const page = await caches.match(offlinePage, { cacheName: offlineCache });
        if (!page) return network ?? Response.error();

        return new Response(page.body, {
            status: 503,
            headers: {
                'Content-Type': page.headers.get('Content-Type'),
                'Content-Security-Policy': page.headers.get('Content-Security-Policy'),
                'Cache-Control': 'no-store',
                'Referrer-Policy': 'no-referrer',
                'X-Content-Type-Options': 'nosniff',
            },
        });
    })());
});
