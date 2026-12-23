// Keeps the page files for offline starts and shows notifications. Nothing under /api is ever cached.
const CACHE = 'mirza-1';
const SHELL = ['/', '/app.css', '/app.js', '/manifest.webmanifest', '/fonts/vazirmatn.woff2',
  '/fonts/lalezar.woff2', '/icons/icon-192.png'];
const TITLES = { entered: 'وارد کلاس شدید', left: 'از کلاس خارج شدید', problem: 'نیاز به توجه', discovered: 'برنامه آماده است',
  reminder: 'کلاس نزدیک است' };

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys()
    .then(names => Promise.all(names.filter(name => name !== CACHE).map(name => caches.delete(name))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== location.origin || !SHELL.includes(url.pathname)) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    try {
      const response = await fetch(event.request);
      if (response.ok) await cache.put(url.pathname, response.clone());
      return response;
    } catch (error) {
      const saved = await cache.match(url.pathname);
      if (saved) return saved;
      throw error;
    }
  })());
});

self.addEventListener('push', event => {
  const { kind, body } = event.data ? event.data.json() : { kind: 'problem', body: 'برنامه را باز کنید.' };
  event.waitUntil(self.registration.showNotification(TITLES[kind] || 'میرزا', {
    body, lang: 'fa', dir: 'rtl', icon: '/icons/icon-192.png', badge: '/icons/badge.png'
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({ type: 'window' })
    .then(([open]) => open ? open.focus() : self.clients.openWindow('/')));
});
