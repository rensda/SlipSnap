/* Service Worker: nur die App-Hülle wird gecacht, niemals Dokumente oder API-Antworten.
   Ausnahme: über das Teilen-Menü (Android) empfangene Dateien liegen kurz in SHARE,
   bis die App sie übernimmt und den Cache sofort leert. */
const CACHE = "slipsnap-shell-v6";
const SHARE = "slipsnap-share";
const SHELL = ["/", "/static/styles.css", "/static/widgets.css", "/static/en.js", "/static/widgets.js", "/static/start.js", "/static/app.js",
  "/static/icons/icon-512.png", "/manifest.webmanifest"];
let silentUntil = 0;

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
          // Der Absender bestimmt den Typ: Als Seite geöffnet darf die Datei nie zu HTML von SlipSnap werden
          "Content-Type": "application/octet-stream", "X-Type": encodeURIComponent(f.type), "X-Name": encodeURIComponent(f.name || "datei") } }));
      }
      return Response.redirect("/#/geteilt", 303);
    })());
    return;
  }
  if (e.request.method !== "GET" || url.origin !== location.origin || /^\/(api|shared)\//.test(url.pathname)) return;
  // Netzwerk zuerst (damit Updates sofort ankommen). Antwortet der Server nicht (Handy nicht im Heimnetz) oder nur der
  // Proxy davor (Neustart), kommt nach höchstens 3 Sekunden die gespeicherte Hülle statt einer weißen Seite
  const net = fetch(e.request).then((res) => {
    if (res.ok && SHELL.includes(url.pathname)) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
    return res;
  });
  e.waitUntil(net.catch(() => {}));
  const late = new Promise((r) => setTimeout(r, Date.now() < silentUntil ? 0 : 3000));
  e.respondWith((async () => {
    const res = await Promise.race([net, late]).catch(() => null);
    if (res && res.status < 500) return res;
    silentUntil = Date.now() + 5000; // die übrigen Dateien der Hülle nicht nochmals je 3 Sekunden abwarten
    const shell = await caches.open(CACHE); // nur hier suchen, nicht in SHARE
    // zuerst genau diese Version: sonst käme die älteste gespeicherte
    return (await shell.match(e.request)) || (await shell.match(e.request, { ignoreSearch: true })) || net;
  })());
});
