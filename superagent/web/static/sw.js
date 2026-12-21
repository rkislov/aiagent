// Documents, login pages, API responses and access tokens never enter Cache Storage.
self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.mode !== 'navigate' || new URL(request.url).pathname !== '/') return;
  event.respondWith(fetch(request).catch(() => new Response(
    '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>aiagent</title><body><h1>Нет подключения к aiagent</h1><p>Проверьте сеть или корпоративный VPN.</p><a href="/">Повторить</a></body></html>',
    {headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}})));
});
