"""app/static/sw.js in Node, mit nachgebautem Cache-Speicher und ohne erreichbaren Server."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SW = Path(__file__).resolve().parent.parent / "app" / "static" / "sw.js"

HARNESS = """
const handlers = {}, stores = new Map();
const path = (r, o) => { const u = new URL(r.url || r, "https://slipsnap.test"); return u.pathname + (o && o.ignoreSearch ? "" : u.search); };
class Cache {
  items = new Map();
  async put(r, res) { this.items.set(path(r), res); }
  async match(r, o) { for (const [k, v] of this.items) if ((o && o.ignoreSearch ? k.split("?")[0] : k) === path(r, o)) return v.clone(); }
}
globalThis.caches = {
  async open(n) { if (!stores.has(n)) stores.set(n, new Cache()); return stores.get(n); },
  async delete(n) { return stores.delete(n); },
  async keys() { return [...stores.keys()]; },
  async match(r, o) { for (const c of stores.values()) { const x = await c.match(r, o); if (x) return x; } },
};
globalThis.self = { addEventListener: (t, f) => { handlers[t] = f; }, clients: { claim() {} }, skipWaiting() {} };
globalThis.location = { origin: "https://slipsnap.test" };
globalThis.fetch = async () => { throw new TypeError("offline"); };
const redirect = Response.redirect;
Response.redirect = (u, s) => redirect.call(Response, new URL(u, location.origin), s);
new Function(require("fs").readFileSync(process.argv[1], "utf8"))();
async function ask(request) {
  let answer = null;
  handlers.fetch({ request, respondWith: (p) => { answer = p; }, waitUntil() {} });
  if (!answer) return "Browser";
  try { return await (await answer).text(); } catch (e) { return "offline"; }
}
(async () => {
  const form = new FormData();
  form.append("files", new File(["geteilt"], "Beleg.pdf", { type: "text/html" }));
  await ask(new Request("https://slipsnap.test/share", { method: "POST", body: form }));
  const kept = await stores.get("slipsnap-share").match("/shared/0");
  for (const n of stores.keys()) if (n.startsWith("slipsnap-shell")) stores.delete(n);
  const shell = await caches.open(new Function(require("fs").readFileSync(process.argv[1], "utf8") + "; return CACHE;")());
  await shell.put("/", new Response("Hülle"));
  await stores.get("slipsnap-share").put("/fremd", new Response("geteilt"));
  const get = (p) => ask(new Request("https://slipsnap.test" + p));
  console.log(JSON.stringify({ type: kept.headers.get("Content-Type"), sent: decodeURIComponent(kept.headers.get("X-Type")),
    name: kept.headers.get("X-Name"), body: await kept.text(), shared: await get("/shared/0"), other: await get("/fremd"),
    shell: await get("/"), query: await get("/?neu=1"), api: await get("/api/docs") }));
})();
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node fehlt")
def test_shared_files_are_never_a_page_of_slipsnap():
    """Auch fremde Webseiten können an /share senden und bestimmen den Typ. Ohne Netz kam die Datei als Seite aus dem Cache."""
    out = subprocess.run(["node", "-e", HARNESS, str(SW)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {
        "type": "application/octet-stream", "sent": "text/html", "name": "Beleg.pdf", "body": "geteilt",
        "shared": "Browser", "other": "offline", "shell": "Hülle", "query": "Hülle", "api": "Browser"}
