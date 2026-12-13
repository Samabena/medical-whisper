// Service worker de la PWA Djeli (PROD-23.3).
//
// Il ne met en cache QUE l'interface (page, scripts, styles, icônes) pour que l'application
// s'ouvre vite, même sur un réseau faible. Jamais l'API (/v1, /admin/api) ni le WebSocket :
// rien de la consultation (formulaire, phrases, audio) n'est stocké sur le téléphone.
const CACHE = "djeli-shell-v1";
const SHELL = ["/m", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

const neverCache = (url) =>
  url.origin !== self.location.origin ||
  url.pathname.startsWith("/v1/") ||
  url.pathname.startsWith("/admin/api") ||
  url.pathname.startsWith("/health");

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || neverCache(url)) return; // réseau direct, aucun cache

  if (req.mode === "navigate") {
    // Page : réseau d'abord (toujours la dernière version), cache seulement hors ligne.
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok && url.pathname === "/m") {
            const copie = res.clone();
            caches.open(CACHE).then((c) => c.put("/m", copie));
          }
          return res;
        })
        .catch(() => caches.match("/m"))
    );
    return;
  }
  // Scripts, styles, icônes (noms versionnés par Vite) : cache d'abord.
  event.respondWith(
    caches.match(req).then(
      (hit) =>
        hit ||
        fetch(req).then((res) => {
          if (res.ok) {
            const copie = res.clone();
            caches.open(CACHE).then((c) => c.put(req, copie));
          }
          return res;
        })
    )
  );
});
