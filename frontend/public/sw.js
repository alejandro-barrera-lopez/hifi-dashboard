const offlinePage = `<!doctype html>
<html lang="es">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HiFi Streamer · Sin conexión</title>
<style>
  :root { color-scheme: dark; font: 1rem/1.5 system-ui, sans-serif; background: #111210; color: #f3f4ed; }
  body { margin: 0; min-height: 100dvh; display: grid; place-items: center; }
  main { padding: 1.5rem; max-width: 24rem; }
  a { color: #c6ef73; display: inline-flex; align-items: center; min-height: 44px; }
</style>
<main>
<h1>Sin conexión</h1>
<p>Conéctate al reproductor para consultar el estado y controlar la reproducción.</p>
<a href="/">Volver a intentar</a>
</main>
</html>`;

self.addEventListener('install', event => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener('activate', event => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  // Only serve an offline page for same-origin UI navigation. API calls, events,
  // authenticated pages and assets are never stored in service-worker caches.
  if (request.method !== 'GET' || request.mode !== 'navigate' ||
      url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return;

  event.respondWith(fetch(request, { cache: 'no-store' }).catch(() =>
    new Response(offlinePage, {
      status: 503,
      headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
    }),
  ));
});
