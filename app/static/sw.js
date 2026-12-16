/* Service Worker: nur die App-Hülle wird gecacht, niemals Dokumente oder API-Antworten.
   Ausnahme: über das Teilen-Menü (Android) empfangene Dateien liegen kurz in SHARE,
   bis die App sie übernimmt und den Cache sofort leert. */
const CACHE = "slipsnap-shell-v3";
const SHARE = "slipsnap-share";
const SHELL = ["/", "/static/styles.css", "/static/app.js", "/static/icons/icon-512.png", "/manifest.webmanifest"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE && k !== SHARE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method === "POST" && url.origin === location.origin && url.pathname === "/share") {
    e.respondWith((async () => {
      const form = await e.request.formData();
      await caches.delete(SHARE);
      const cache = await caches.open(SHARE);
      let i = 0;
      for (const f of form.getAll("files")) {
        if (!(f instanceof File)) continue;
        await cache.put(`/shared/${i++}`, new Response(f, { headers: {
          "Content-Type": f.type || "application/octet-stream", "X-Name": encodeURIComponent(f.name || "datei") } }));
      }
      return Response.redirect("/#/geteilt", 303);
    })());
    return;
  }
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  // Netzwerk zuerst (damit Updates sofort ankommen), Cache nur offline
  e.respondWith(
    fetch(e.request).then((res) => {
      if (res.ok && SHELL.includes(url.pathname)) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
      return res;
    }).catch(() => caches.match(e.request, { ignoreSearch: true }))
  );
});
