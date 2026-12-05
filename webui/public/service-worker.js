const offlineCachePrefix = 'onmyoji-pwa-offline-';
const offlineCache = `${offlineCachePrefix}v2`;
const offlinePage = '/offline.html';

self.addEventListener('install', (event) => {
    event.waitUntil((async () => {
        const cache = await caches.open(offlineCache);
        await cache.add(new Request(offlinePage, { cache: 'no-store', credentials: 'omit', redirect: 'error' }));
        await self.skipWaiting();
    })());
});

self.addEventListener('activate', (event) => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        await Promise.all(names
            .filter((name) => name.startsWith(offlineCachePrefix) && name !== offlineCache)
            .map((name) => caches.delete(name)));
        await self.clients.claim();
    })());
});

self.addEventListener('fetch', (event) => {
    const { request } = event;
    if (request.mode !== 'navigate' || request.destination !== 'document' || request.method !== 'GET') return;

    const url = new URL(request.url);
    if (url.origin !== self.location.origin || !['/', '/index.php'].includes(url.pathname)
        || url.searchParams.has('asset') || url.searchParams.has('api')) return;

    event.respondWith(fetch(request).catch(async () => {
        const page = await caches.match(offlinePage, { cacheName: offlineCache });
        if (!page) return Response.error();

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
    }));
});
