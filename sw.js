// MoneyFlow Portal v20.0 — Network-First Auto-Purge Service Worker
const CACHE_NAME = "moneyflow-v20.0";

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  if (req.mode === "navigate" || url.pathname === "/" || url.pathname.endsWith(".html") || url.pathname.endsWith("sw.js")) {
    event.respondWith(
      fetch(req, { cache: "no-store" })
        .then(res => { const c = res.clone(); caches.open(CACHE_NAME).then(ca => ca.put(req, c)).catch(() => {}); return res; })
        .catch(() => caches.match(req))
    );
    return;
  }
  event.respondWith(
    fetch(req)
      .then(res => { const c = res.clone(); caches.open(CACHE_NAME).then(ca => ca.put(req, c)).catch(() => {}); return res; })
      .catch(() => caches.match(req))
  );
});
