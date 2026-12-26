"""Die Oberfläche in echten Browsern: Safari am Mac, Firefox, Edge und Chrome.

Läuft nur, wenn SLIPSNAP_BROWSERS gesetzt ist (z. B. „firefox,edge“), siehe .github/workflows/browser.yml. Ohne Mac
kommt „webkit“ Safari am nächsten: dieselbe Engine unter Linux (Pakete webkit2gtk-driver und xvfb, mit xvfb-run starten).
Passkeys kann kein Browser ohne Gerät: navigator.credentials wird durch einen Schlüssel im Browser ersetzt, dessen
Antworten der echte Server prüft. So lässt sich auch nachstellen, was Safari macht: gar nicht antworten."""
from __future__ import annotations

import json
import os
import socket
import ssl
import subprocess
import threading
import time

import pytest

BROWSERS = [b for b in os.environ.get("SLIPSNAP_BROWSERS", "").split(",") if b]
if not BROWSERS:
    pytest.skip("SLIPSNAP_BROWSERS ist nicht gesetzt", allow_module_level=True)

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from selenium import webdriver  # noqa: E402
from selenium.webdriver.common.action_chains import ActionChains  # noqa: E402
from selenium.webdriver.common.by import By  # noqa: E402
from selenium.webdriver.support.ui import WebDriverWait  # noqa: E402
from urllib3.exceptions import ReadTimeoutError  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from conftest import jpeg_bytes  # noqa: E402
from softauthn import SoftAuthenticator  # noqa: E402

# Ersatz für navigator.credentials. window.pk.mode: ok | hang (Safari: antwortet nie, auch nicht auf abort)
# | dup (Passkey gibt es schon; Safari nennt dabei keinen Text) | late (PRF erst bei der ersten Anmeldung)
FAKE = """
const enc = new TextEncoder(), cat = (...a) => { const l = a.map((x) => new Uint8Array(x)); const o = new Uint8Array(l.reduce((n, x) => n + x.length, 0)); let i = 0; for (const x of l) { o.set(x, i); i += x.length; } return o; };
const sha = async (x) => new Uint8Array(await crypto.subtle.digest("SHA-256", x)), hex = (s) => Uint8Array.from(s.match(/../g), (h) => parseInt(h, 16));
const b64 = (x) => btoa(String.fromCharCode(...new Uint8Array(x))).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
const pk = window.pk = { mode: "ok", calls: [], keys: window.pk ? window.pk.keys : [] };
const client = (type, o) => enc.encode(JSON.stringify({ type, challenge: b64(o.challenge), origin: location.origin, crossOrigin: false }));
const prf = async (k, o) => (await sha(cat(k.id, o.extensions.prf.eval.first))).buffer;
const int = (x) => { let i = 0; while (i < 31 && !x[i]) i++; x = x.slice(i); if (x[0] & 128) x = cat([0], x); return cat([2, x.length], x); };
async function answer(kind, { publicKey: o, signal }) {
  pk.calls.push(kind);
  if (pk.mode === "hang" || (pk.mode === "late-hang" && kind === "get")) return new Promise(() => {});
  if (pk.mode === "dup") throw new DOMException("", "InvalidStateError");
  if (kind === "create") {
    const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign"]);
    const pub = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey)), id = crypto.getRandomValues(new Uint8Array(16));
    const key = { id, key: pair.privateKey, user: o.user.id }; pk.keys.push(key);
    const auth = cat(await sha(enc.encode(o.rp.id)), [0x45, 0, 0, 0, 0], new Uint8Array(16), [0, 16], id,
      hex("a5010203262001215820"), pub.slice(1, 33), hex("225820"), pub.slice(33));
    const att = cat(hex("a363666d74646e6f6e656761747453746d74a0686175746844617461"), [0x58, auth.length], auth);
    const out = pk.mode.startsWith("late") ? { enabled: true } : { enabled: true, results: { first: await prf(key, o) } };
    return { id: b64(id), rawId: id.buffer, type: "public-key", getClientExtensionResults: () => ({ prf: out }),
      response: { clientDataJSON: client("webauthn.create", o).buffer, attestationObject: att.buffer, getTransports: () => ["internal"] } };
  }
  const key = pk.keys[pk.keys.length - 1], auth = cat(await sha(enc.encode(o.rpId)), [5, 0, 0, 0, 0]), cd = client("webauthn.get", o);
  const s = new Uint8Array(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key.key, cat(auth, await sha(cd))));
  const r = int(s.slice(0, 32)), t = int(s.slice(32));
  const first = pk.mode === "noprf" ? {} : { prf: { results: { first: await prf(key, o) } } };
  return { id: b64(key.id), rawId: key.id.buffer, type: "public-key", getClientExtensionResults: () => first,
    response: { clientDataJSON: cd.buffer, authenticatorData: auth.buffer, signature: cat([0x30, r.length + t.length], r, t).buffer, userHandle: key.user } };
}
window.PublicKeyCredential = window.PublicKeyCredential || function () {};
Object.defineProperty(navigator, "credentials", { configurable: true, value: { create: (o) => answer("create", o), get: (o) => answer("get", o) } });
if (typeof askBrowser === "function") askBrowser.hint = 300;
document.styleSheets[0].insertRule("*, *::before { animation: none !important; transition: none !important }"); // sonst geht ein Klick daneben
window.errors = window.errors || [];
window.addEventListener("error", (e) => window.errors.push(e.message)); window.addEventListener("unhandledrejection", (e) => window.errors.push(String(e.reason)));
"""


def start(name: str):
    if name == "webkit":  # WebKitGTK: Paket webkit2gtk-driver, braucht einen Bildschirm (xvfb-run)
        from selenium.webdriver.webkitgtk.options import Options
        from selenium.webdriver.webkitgtk.service import Service
        o = Options()
        o.binary_location = os.environ.get("WEBKIT_BROWSER", "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/MiniBrowser")
        o.add_argument("--automation")
        o.set_capability("browserName", "MiniBrowser")
        o.set_capability("acceptInsecureCerts", True)
        return webdriver.WebKitGTK(options=o, service=Service(os.environ.get("WEBKIT_DRIVER", "/usr/bin/WebKitWebDriver")))
    if name == "safari":
        o = webdriver.SafariOptions()
        o.set_capability("acceptInsecureCerts", True)
        return webdriver.Safari(options=o)
    kind = {"firefox": "Firefox", "edge": "Edge", "chrome": "Chrome"}[name]
    module = getattr(webdriver, name)
    o = getattr(webdriver, f"{kind}Options")()
    o.accept_insecure_certs = True
    if os.environ.get(f"{name.upper()}_BROWSER"):
        o.binary_location = os.environ[f"{name.upper()}_BROWSER"]
    for arg in ("-headless",) if name == "firefox" else ("--headless=new", "--no-sandbox"):
        o.add_argument(arg)
    path = os.environ.get(f"{name.upper()}_DRIVER")
    return getattr(webdriver, kind)(options=o, service=module.service.Service(path) if path else None)


@pytest.fixture(scope="module", params=BROWSERS)
def driver(request):
    for last in (False, True):
        d = start(request.param)
        try:
            d.set_window_size(1100, 800)
            break
        except ReadTimeoutError:  # Edge hing auf GitHub schon beim Start, bevor SlipSnap offen war
            d.service.stop()
            if last:
                raise
    print(request.param, d.capabilities.get("browserVersion"), d.execute_script("return navigator.userAgent"))
    yield d
    d.quit()


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    d = tmp_path_factory.mktemp("tls")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost", "-addext",
                    "subjectAltName=DNS:localhost", "-keyout", d / "key.pem", "-out", d / "cert.pem"], check=True, capture_output=True)
    return d


class Page:
    """Die App in einem Browser, angemeldet als erster Benutzer (Admin) mit zwei Passkeys."""

    def __init__(self, driver, origin, ocr, cert):
        self.d, self.origin, self.ocr = driver, origin, ocr
        self.api = httpx.Client(base_url=origin, headers={"Origin": origin}, verify=ssl.create_default_context(cafile=cert), trust_env=False, timeout=30)
        self.auth = SoftAuthenticator("localhost", origin)
        self.code = self.register("/api/setup/begin", username="anna", display_name="Anna")["recovery_code"]
        self.register("/api/passkeys/begin")

    def register(self, path, **body):
        r = self.api.post(path, json=body or None).json()
        cred, cid = self.auth.create(r["options"])
        r = self.api.post("/api/register/finish", json={"credential": cred, "prf_output": self.auth.prf_output(cid, r["prf_salt"])})
        assert r.status_code == 200, r.text
        return r.json()

    def add_doc(self) -> str:
        r = self.api.post("/api/docs", files={"files": ("bon.jpg", jpeg_bytes(unique=True), "image/jpeg")}, data={"visibility": "shared"})
        assert r.status_code == 200, r.text
        self.ocr.wait(60)  # sonst bremst die Texterkennung den Browser
        return r.json()["id"]

    def passkeys(self):
        return len(self.api.get("/api/passkeys").json()["passkeys"])

    def open(self, path="#/", login=False):
        self.d.get(self.origin + "/static/styles.css")
        self.d.delete_all_cookies()
        self.d.execute_script("localStorage.clear(); localStorage.setItem('slipsnap.lang', 'de')")
        if login:
            self.d.add_cookie({"name": "slipsnap_sid", "value": self.api.cookies["slipsnap_sid"], "path": "/", "secure": True})
        self.d.get(f"{self.origin}/{path}")
        self.wait("const a = document.querySelector('#app'); return !!a && !!a.innerHTML")
        self.d.execute_script(FAKE)

    def js(self, code, *args):
        return self.d.execute_script(code, *args)

    def mode(self, mode):
        self.js("pk.mode = arguments[0]; pk.calls = []", mode)

    def wait(self, code, seconds=6):
        return WebDriverWait(self.d, seconds, 0.05).until(lambda d: d.execute_script(code), code)

    def click(self, css):
        self.wait(f"const b = document.querySelector({json.dumps(css)}); return b && !b.disabled")
        button = self.d.find_element(By.CSS_SELECTOR, css)
        self.js("arguments[0].scrollIntoView({ block: 'center' })", button)  # sonst liegt er womöglich unter der Kopfzeile
        button.click()

    def free(self, css):
        """Der Knopf dreht sich nicht mehr"""
        return self.wait(f"const b = document.querySelector({json.dumps(css)}); return b && !b.disabled && !b.querySelector('.spinner')")

    def title(self, text):
        return self.wait(f"const t = document.querySelector('#app .title-inline, #app h1'); return t && t.textContent.includes('{text}')")


@pytest.fixture
def page(driver, tls, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    origin = f"https://localhost:{port}"
    app = create_app(Settings(data_dir=tmp_path / "data", master_key_file=tmp_path / "keys" / "master.key", rp_id="localhost",
                              rp_name="SlipSnap", origin=origin, version="2.0", built="2026-12-26", max_upload_mb=5,
                              session_days=1), start_scheduler=False)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           ssl_certfile=str(tls / "cert.pem"), ssl_keyfile=str(tls / "key.pem"), timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive()
        time.sleep(0.02)
    yield Page(driver, origin, app.state.ctx.ocr, tls / "cert.pem")
    driver.get("about:blank")
    server.should_exit = True
    thread.join(20)
    app.state.ctx.ocr.wait(60)


# ---------------------------------------------------------------- Passkeys

def test_add_passkey(page):
    page.open("#/passkeys", login=True)
    page.click("#add")
    page.wait("return document.querySelectorAll('[data-del]').length === 3")
    assert page.passkeys() == 3


def test_add_passkey_when_the_browser_never_answers(page):
    """Safari zeigt manchmal kein Fenster und antwortet nie: abbrechen können, und der nächste Versuch klappt"""
    page.open("#/passkeys", login=True)
    page.mode("hang")
    page.click("#add")
    page.wait("return document.querySelector('.sheet') && document.querySelector('.sheet').textContent.includes('Kein Fenster')")
    page.click(".sheet [data-close]")
    page.free("#add")
    assert page.js("return !document.querySelector('.sheet')")
    page.mode("ok")
    page.click("#add")
    page.wait("return document.querySelectorAll('[data-del]').length === 3")


def test_passkey_request_ends_by_itself(page):
    page.open("#/passkeys", login=True)
    page.js("askBrowser.limit = 600")
    page.mode("hang")
    page.click("#add")
    page.free("#add")
    assert "nicht geantwortet" in page.js("return document.querySelector('#toast').textContent")
    assert page.js("return !document.querySelector('.sheet')")


def test_leaving_the_page_ends_the_passkey_request(page):
    page.open(login=False)
    page.mode("hang")
    page.click("#login")
    page.wait("return pk.calls.length === 1")
    page.js("location.hash = '#/wiederherstellen'")
    page.title("Wiederherstellen")
    page.js("location.hash = '#/'")
    page.mode("ok")
    page.free("#login")
    assert page.js("return !document.querySelector('.sheet')")


def test_existing_passkey_is_explained(page):
    page.open("#/passkeys", login=True)
    page.mode("dup")
    page.click("#add")
    page.wait("return document.querySelector('#toast').textContent.includes('schon einen Passkey')")
    page.free("#add")


@pytest.mark.parametrize("mode", ["ok", "hang", "later"])
def test_recovery_key_signs_in_whatever_the_passkey_does(page, mode):
    page.open("#/wiederherstellen")
    page.mode("hang" if mode == "hang" else "ok")
    page.js("document.querySelector('#un').value = 'anna'; document.querySelector('#rc').value = arguments[0]", page.code)
    page.click("#go")
    page.wait("return !!document.querySelector('#newpk')")  # angemeldet, der Passkey kommt mit einem eigenen Tipp
    assert page.js("return pk.calls.length") == 0
    if mode != "later":
        page.click("#newpk")
    if mode == "hang":
        page.click(".sheet [data-close]")
        page.free("#newpk")
    if mode != "ok":
        page.click("#later")
    page.wait("return document.querySelector('#hedit')")  # die Startseite
    assert page.passkeys() == (3 if mode == "ok" else 2)


def test_going_back_after_the_recovery_key_shows_the_documents(page):
    """Angemeldet ist man ab dem Schlüssel, auch wenn man den Schritt mit dem neuen Passkey mit „Zurück“ verlässt"""
    page.open()
    page.click("a[href='#/wiederherstellen']")
    page.wait("return !!document.querySelector('#rc')")  # die Seite wechselt erst nach dem Klick
    page.js("document.querySelector('#un').value = 'anna'; document.querySelector('#rc').value = arguments[0]", page.code)
    page.click("#go")
    page.wait("return !!document.querySelector('#newpk')")
    page.js("history.back()")
    page.wait("return document.querySelector('#hedit')")  # die Startseite


def test_prf_only_after_a_second_answer(page):
    """Manche Geräte liefern den Schlüssel erst beim Anmelden. Bleibt das aus, geht es mit der Passphrase weiter."""
    page.open("#/passkeys", login=True)
    page.mode("late")
    page.click("#add")
    page.wait("return document.querySelectorAll('[data-del]').length === 3")
    page.js("askBrowser.limit = 600")
    page.mode("late-hang")
    page.click("#add")
    page.wait("return !!document.querySelector('#pp1')")
    page.js("document.querySelector('#pp1').value = document.querySelector('#pp2').value = 'lange passphrase'")
    page.click("#ppok")
    page.wait("return document.querySelectorAll('[data-del]').length === 4")


def test_sign_in_and_cancelled_unlock(page):
    page.open("#/passkeys", login=True)
    page.click("#add")
    page.wait("return document.querySelectorAll('[data-del]').length === 3")
    page.d.delete_all_cookies()
    page.js("sessionLost()")
    page.mode("noprf")  # Passkey stimmt, liefert aber keinen Schlüssel: „Entsperren“ fragt danach
    page.click("#login")
    page.click(".sheet [data-close]")
    page.free("#login")
    page.mode("ok")
    page.click("#login")
    page.title("Passkeys")  # dort, wo man abgemeldet wurde


# ---------------------------------------------------------------- Dateien
# Chrome und Edge am Mac und unter Windows: canShare sagt immer ja, bei ZIP und Backup lehnt share() dann ab
SHARE = """
Object.defineProperty(navigator, "canShare", { configurable: true, value: () => true });
Object.defineProperty(navigator, "share", { configurable: true, value: async ({ files }) => {
  if (files && !files[0].name.endsWith(".pdf")) throw new DOMException("Permission denied", "NotAllowedError"); window.shared = files ? files[0].name : "text"; } });
window.open = (url) => { window.opened = url; return null; };
"""


def test_zip_can_be_downloaded_where_sharing_is_refused(page):
    page.add_doc()
    page.open("#/dokumente", login=True)
    page.js(SHARE)
    page.click("a[href*='export.zip']")
    page.wait("return !!document.querySelector('#fdl')")
    assert page.js("return document.querySelector('.sheet .btn').id") == "fdl"
    assert page.js("return document.querySelector('#fdl').download").endswith(".zip")
    page.click("#fshare")
    page.wait("return document.querySelector('#toast').textContent.includes('Herunterladen')")


def test_print_opens_the_pdf(page):
    page.open(f"#/dokument/{page.add_doc()}", login=True)
    page.js(SHARE)
    page.click("a[data-file=print]")
    path = page.wait("return window.opened").removeprefix(page.origin)
    r = page.api.get(path)
    assert r.headers["content-type"] == "application/pdf" and r.headers["content-disposition"].startswith("inline")
    page.click("a[data-file='']")  # Teilen
    page.click("#fshare")
    page.wait("return (window.shared || '').endsWith('.pdf')")


def test_recovery_key_is_shown_until_confirmed(page):
    page.open("#/", login=True)
    page.js(SHARE)
    page.js("Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (t) => { window.copied = t; } } });"
            "showRecoveryCode('ABCD-EFGH').then(() => { window.confirmed = true; })")
    page.js("document.querySelector('.backdrop').click()")  # Klick neben das Blatt
    page.click("#rccopy")
    page.wait("return window.copied === 'ABCD-EFGH'")
    page.click("#rcok")
    page.wait("return window.confirmed && !document.querySelector('.sheet')")


# ---------------------------------------------------------------- Startseite
ORDER = "return [...document.querySelectorAll('#home-grid .w-cell')].map((c) => c.dataset.id)"


def test_start_page_is_assembled_from_widgets(page):
    """Entfernen, hinzufügen, Größe ändern, mit den Knöpfen verschieben: sofort sichtbar und nach dem Neuladen noch so"""
    def saved():
        page.wait("return Promise.resolve(saveWidgets.queue).then(() => true)")
        return [(w["id"], w["size"]) for w in page.api.get("/api/home").json()["widgets"]]

    page.add_doc()
    page.open("#/", login=True)
    page.click("#hedit")
    before = page.js(ORDER)
    page.click(f".w-cell[data-id='{before[1]}'] [data-do=off]")
    page.wait(f"return !document.querySelector('.w-cell[data-id={before[1]}]')")
    assert [w for w, _ in saved()] == before[:1] + before[2:]
    page.click("#hadd")
    page.click(".w-shop article[data-id=bon] .w-add")
    page.wait("return document.querySelector('.w-cell[data-id=bon]') && !document.querySelector('.w-shop article[data-id=bon]')")
    page.click(".sheet [data-close]")
    page.click(".w-cell[data-id=bon] [data-do=up]")
    order = page.js(ORDER)
    assert order.index("bon") == len(order) - 2
    page.click(".w-cell[data-id=todo] [data-do=size]")
    page.wait("return document.querySelector('.w-cell[data-id=todo]').dataset.size === 's'")
    assert ("todo", "s") in saved()
    page.click("#hdone")
    page.wait("return document.querySelector('#hedit')")
    page.open("#/", login=True)
    page.wait("return document.querySelector('.w-cell')")
    assert page.js(ORDER) == order == [w for w, _ in saved()]
    page.click("#hedit")
    page.click("#hreset")
    page.click("#really")
    page.wait(f"return document.querySelectorAll('#home-grid .w-cell').length === {len(before)}")
    page.wait("return Promise.resolve(saveWidgets.queue).then(() => true)")
    assert page.api.get("/api/home").json()["widgets"] is None and page.js(ORDER) == before


def test_widgets_can_be_dragged(page):
    page.add_doc()
    page.open("#/", login=True)
    page.click("#hedit")
    before = page.js(ORDER)
    grip = page.d.find_element(By.CSS_SELECTOR, f".w-cell[data-id='{before[1]}'] .w-grip")
    target = page.d.find_element(By.CSS_SELECTOR, f".w-cell[data-id='{before[0]}'] .w-bar b")
    mouse = ActionChains(page.d, duration=100)
    mouse.click_and_hold(grip).move_to_element(target).move_by_offset(0, -20).pause(0.5).release().perform()
    page.wait("return !document.querySelector('.dragging')")
    assert page.js(ORDER)[:2] == [before[1], before[0]]
    page.wait("return Promise.resolve(saveWidgets.queue).then(() => true)")
    assert [w["id"] for w in page.api.get("/api/home").json()["widgets"]] == page.js(ORDER)


def test_unsaved_widget_change_is_taken_back(page):
    page.add_doc()
    page.open("#/", login=True)
    page.click("#hedit")
    before = page.js(ORDER)
    page.js("window.fetch = async () => { throw new TypeError('offline'); }")
    page.click(f".w-cell[data-id='{before[0]}'] [data-do=off]")
    page.wait("return document.querySelector('#toast').classList.contains('show')")
    assert page.js(ORDER) == before


def test_start_page_leads_to_the_documents(page):
    """Suche, Monatswechsel und der Weg aus einem Beleg zurück auf die Startseite"""
    doc = page.add_doc()
    page.api.patch(f"/api/docs/{doc}", json={"doc_date": "2024-02-29", "merchant": "Greißlerei Muster", "amount": "12.50"})
    page.open("#/", login=True)
    now = page.wait("const h = document.querySelector('#home h1'); return document.querySelector('.w-cell') && h.textContent")
    page.click("#hprev")
    page.wait(f"return document.querySelector('#home h1').textContent !== '{now}' && !document.querySelector('#hnext').disabled")
    page.js("showMonth('2024-02')")
    page.wait("return document.querySelector('#home h1').textContent.includes('Februar')")
    page.wait("return document.querySelector('#hprev').disabled && !document.querySelector('#home-grid.loading') && document.querySelector('#home-grid a[href*=\"#/dokument/\"]')")
    page.click(f"#home-grid a[href='#/dokument/{doc}']")
    page.click(".doc-nav a[href='#/']")
    page.wait("return document.querySelector('#home h1') && document.querySelector('#home h1').textContent.includes('Februar')")
    page.wait("return document.querySelector('#home-grid [name=q]')")
    page.js("const f = document.querySelector('[data-search]'); f.elements.q.value = 'Greißlerei'; f.querySelector('[type=submit]') ? f.querySelector('[type=submit]').click() : f.requestSubmit()")
    page.wait(f"return location.hash === '#/dokumente' && document.querySelector('#list .swipe[data-id=\"{doc}\"]')")


def test_fresh_numbers_do_not_disturb(page):
    """Neue Daten kommen, während jemand tippt, mit der Tastatur blättert oder umbaut"""
    page.add_doc()
    page.open("#/", login=True)
    page.wait("return document.querySelector('.w-cell')")
    page.d.find_element(By.CSS_SELECTOR, "#home-grid [name=q]").send_keys("Muster")
    page.wait("return loadHome().then(() => true)")
    assert page.js("return document.activeElement.name === 'q' && document.activeElement.value") == "Muster"
    page.js("document.activeElement.blur()")
    time.sleep(0.5)
    assert page.js("return document.querySelector('#home-grid [name=q]').value") == "Muster"
    page.js("document.querySelector('#hedit').focus()")
    page.wait("return loadHome().then(() => true)")
    assert page.js("return document.activeElement.id") == "hedit"
    # Während die Antwort unterwegs ist, wird ein Widget entfernt: Es darf nicht zurückkommen
    page.click("#hedit")
    page.js("const f = window.fetch; window.fetch = async (u, o) => { const r = await f(u, o); if (/home$/.test(u)) await new Promise((ok) => setTimeout(ok, 600)); return r; };"
            "window.late = loadHome()")
    time.sleep(0.1)
    page.js("document.querySelector('.w-cell[data-id=jahr] [data-do=off]').click()")
    page.wait("return window.late.then(() => true)")
    page.click("#hdone")
    page.wait("return Promise.resolve(saveWidgets.queue).then(() => loadHome()).then(() => true)")
    assert "jahr" not in page.js(ORDER)
    # „Alle Dokumente“ zeigt wirklich alle, auch wenn die Liste vorher gefiltert war
    page.js("openDocList('q=gibtesnicht')")
    page.wait("return document.querySelector('#list')")
    page.js("location.hash = '#/'")
    page.click(".w-cell[data-id=zuletzt] a[href='#/dokumente']")
    page.wait("return document.querySelector('#list .swipe')")


# ---------------------------------------------------------------- Alle Ansichten
def test_settings_show_the_version(page):
    page.open("#/einstellungen", login=True)
    assert page.wait("const f = document.querySelector('#app .footer-note'); return f && f.textContent") == "SlipSnap 2.0 · Stand 26.12.2026"


VIEWS = ["", "dokumente", "erfassen", "uebersicht", "trends", "kategorien", "arten", "papierkorb", "protokoll", "einstellungen", "benutzer",
         "passkeys", "teilen", "email-import", "ki-erkennung", "virenscan", "backup"]


@pytest.mark.parametrize("width", [390, 1100])
def test_every_view_works(page, width):
    """Jede Ansicht erscheint ohne Skriptfehler, und nichts ragt seitlich hinaus"""
    page.add_doc()
    doc = page.add_doc()
    page.d.set_window_size(width, 800)
    try:
        page.open("#/", login=True)
        page.js("window.errors = []")
        for view in [*VIEWS, f"dokument/{doc}"]:
            page.js("document.querySelector('#app').innerHTML = ''; location.hash = arguments[0]", f"#/{view}")
            if view == "":
                page.js("route()")
            page.wait("const a = document.querySelector('#app'); return a.innerHTML && !a.querySelector('#retry') && !a.querySelector('.spinner')")
            assert not page.js("return window.errors"), view
            assert page.js("return document.documentElement.scrollWidth - window.innerWidth") <= 0, view
    finally:
        page.d.set_window_size(1100, 800)
