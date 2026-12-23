"""KI-Erkennung: Anbieter-Reihenfolge, Auswertung der Antwort, Einbindung in die Texterkennung, Einstellungen."""
from __future__ import annotations

import json
import shutil
import socket
import threading
import time
from datetime import date

import httpx
import pytest

from app import ai_vision, extract, ocr, rksv
from conftest import jpeg_bytes

GOOD = {"merchant": "BILLA AG", "date": "2026-11-30", "total": "23.45", "currency": "EUR", "doc_type": "Kassenbon",
        "items": [{"name": "Milch", "qty": 2, "price": "2.58"}], "text": "BILLA AG\nMilch 2,58\nSUMME 23,45"}


@pytest.fixture(autouse=True)
def _fresh():
    ai_vision.reset_cooldowns()
    yield
    ai_vision.reset_cooldowns()


def reply(obj, fence=False) -> httpx.Response:
    content = json.dumps(obj) if not isinstance(obj, str) else obj
    if fence:
        content = f"Hier das Ergebnis:\n```json\n{content}\n```"
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def config(**over) -> dict:
    cfg = ai_vision.default_config()
    cfg["enabled"] = True
    for p in cfg["providers"]:
        if p["id"] == "mistral":
            p.update(enabled=True, api_key="geheim-123")
    cfg.update(over)
    return cfg


class Recorder:
    """MockTransport, der Anfragen mitschreibt; handler(model, url) liefert die Antwort."""

    def __init__(self, handler):
        self.calls: list[tuple[str, str, dict]] = []
        self.handler = handler
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.calls.append((str(request.url), body["model"], dict(request.headers)))
        return self.handler(body["model"], str(request.url), body)


# ---------------------------------------------------------------- recognize
def test_fallback_429_next_model_then_next_provider():
    def handler(model, url, body):
        if "ovh" in url:
            return httpx.Response(429, text="rate limited")
        return reply(GOOD)

    rec = Recorder(handler)
    res = ai_vision.recognize([jpeg_bytes()], config(), transport=rec.transport)
    assert [m for _, m, _ in rec.calls] == ["Qwen2.5-VL-72B-Instruct", "qwen3-vl-30b-a3b", "mistral-small-latest"]
    assert res["provider"] == "Mistral AI" and res["model"] == "mistral-small-latest"
    assert res["merchant"] == "BILLA AG" and res["amount"] == "23.45" and res["date"] == "2026-11-30"
    # Schlüssel nur an den Anbieter, der ihn braucht
    assert "authorization" not in rec.calls[0][2]
    assert rec.calls[2][2]["authorization"] == "Bearer geheim-123"
    # nach 429 pausiert das Modell: nächste Anfrage geht gleich zu Mistral
    rec.calls.clear()
    ai_vision.recognize([jpeg_bytes()], config(), transport=rec.transport)
    assert [m for _, m, _ in rec.calls] == ["mistral-small-latest"]


def test_image_is_sent_as_downscaled_data_url():
    from PIL import Image
    import base64
    import io

    seen = {}

    def handler(model, url, body):
        parts = body["messages"][0]["content"]
        seen["images"] = [p["image_url"]["url"] for p in parts if p["type"] == "image_url"]
        seen["format"] = body.get("response_format")
        return reply(GOOD)

    big = io.BytesIO()
    Image.new("RGB", (2400, 3600), "white").save(big, "PNG")
    rec = Recorder(handler)
    ai_vision.recognize([big.getvalue()] * 6, config(), transport=rec.transport)
    assert len(seen["images"]) == ai_vision.MAX_PAGES
    url = seen["images"][0]
    assert url.startswith("data:image/jpeg;base64,")
    img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert max(img.size) == 1600
    assert seen["format"] == {"type": "json_object"}


@pytest.mark.parametrize("status", [402, 401, 500, 503])
def test_errors_skip_to_next(status):
    def handler(model, url, body):
        if "ovh" in url:
            return httpx.Response(status)
        return reply(GOOD)

    rec = Recorder(handler)
    res = ai_vision.recognize([jpeg_bytes()], config(), transport=rec.transport)
    assert res["model"] == "mistral-small-latest"
    assert ai_vision.last_status()["ovh"]["error"]


def test_timeout_skips_and_all_failing_returns_none():
    def handler(model, url, body):
        raise httpx.ReadTimeout("zu langsam")

    rec = Recorder(handler)
    assert ai_vision.recognize([jpeg_bytes()], config(), transport=rec.transport) is None
    assert len(rec.calls) == 3


def test_json_with_fences_and_prose():
    rec = Recorder(lambda m, u, b: reply(GOOD, fence=True))
    res = ai_vision.recognize([jpeg_bytes()], config(), transport=rec.transport)
    assert res["merchant"] == "BILLA AG" and res["items"] == [{"name": "Milch", "qty": 2.0, "price": "2.58"}]
    assert res["text"].startswith("BILLA AG\nMilch")


def test_not_json_goes_to_next():
    def handler(model, url, body):
        return reply("Das kann ich leider nicht lesen.") if "ovh" in url else reply(GOOD)

    res = ai_vision.recognize([jpeg_bytes()], config(), transport=Recorder(handler).transport)
    assert res["model"] == "mistral-small-latest"


def test_retry_without_response_format():
    def handler(model, url, body):
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format not supported"})
        return reply(GOOD)

    rec = Recorder(handler)
    res = ai_vision.recognize([jpeg_bytes()], config(), transport=rec.transport)
    assert res["model"] == "Qwen2.5-VL-72B-Instruct" and len(rec.calls) == 2


def test_disabled_or_keyless_provider_not_used():
    cfg = config()
    for p in cfg["providers"]:
        if p["id"] == "mistral":
            p["api_key"] = ""  # Schlüssel nötig, fehlt
        if p["id"] == "ovh":
            p["enabled"] = False
    rec = Recorder(lambda m, u, b: reply(GOOD))
    assert ai_vision.recognize([jpeg_bytes()], cfg, transport=rec.transport) is None
    assert rec.calls == []


def test_validation():
    today = date(2026, 12, 19)
    v = ai_vision.validate({"merchant": "  dm  drogerie markt ", "date": "2031-01-01", "total": "-5", "doc_type": "rechnung",
                            "currency": "eur", "items": [{"name": "X"}, "kaputt", {"name": "Y", "price": "1,50"}]}, today=today)
    assert v["merchant"] == "dm drogerie markt"
    assert v["date"] is None  # Zukunft
    assert v["amount"] is None and v["currency"] is None  # negativ
    assert v["doc_type"] == "Rechnung"
    assert v["items"] == [{"name": "Y", "qty": 1.0, "price": "1.50"}]
    assert ai_vision.validate({"date": "1985-05-01"}, today=today)["date"] is None
    assert ai_vision.validate({"date": "31.12.2026"}, today=today)["date"] is None
    assert ai_vision.validate({"date": "2026-12-20"}, today=today)["date"] == "2026-12-20"  # heute + 1
    assert ai_vision.validate({"total": "abc"})["amount"] is None
    assert ai_vision.validate({"total": "1.234,56"})["amount"] == "1234.56"
    assert ai_vision.validate({"total": 12.3, "currency": "CHF"})["amount"] == "12.30"
    assert ai_vision.validate({"total": "1e12"})["amount"] is None
    assert ai_vision.validate({"doc_type": "Liebesbrief"})["doc_type"] is None
    assert len(ai_vision.validate({"merchant": "A" * 500, "text": "x" * 50000})["text"]) == ai_vision.MAX_TEXT


# ---------------------------------------------------------------- Einbindung in die Texterkennung
OCR_FOUND = {"merchant": "BlLLA", "date": "2026-11-03", "amount": "28.45", "currency": "EUR", "doc_type": "Kassenbon",
             "items": []}


@pytest.fixture
def fake_ocr(monkeypatch):
    """Lokale Erkennung festlegen (schnell, unabhängig von Tesseract)."""
    monkeypatch.setattr(ocr, "recognize", lambda contents, **_: "BlLLA\nSUMME 28,45")
    monkeypatch.setattr(extract, "extract", lambda text, people=(): dict(OCR_FOUND, items=[]))
    monkeypatch.setattr(rksv, "scan", lambda contents: None)


def setup_ai(app, handler, **over):
    rec = Recorder(handler)
    app.state.ctx.ocr.ai_transport = rec.transport
    app.state.ctx.settings_store.set(ai_vision.SETTINGS_KEY, config(**over))
    return rec


def upload(app, person, visibility="shared"):
    r = person.upload(visibility)
    assert r.status_code == 200, r.text
    app.state.ctx.ocr.wait(120)
    return person.client.get(f"/api/docs/{r.json()['id']}").json()


def test_worker_prefers_ai(app, admin, fake_ocr):
    rec = setup_ai(app, lambda m, u, b: reply(GOOD))
    d = upload(app, admin)
    m = d["meta"]
    assert len(rec.calls) == 1
    assert m["merchant"] == "BILLA AG" and m["title"] == "BILLA AG"
    assert m["extracted"]["date"] == "2026-11-30" and m["amount"] == "23.45"
    assert m["doc_date"] == date.today().isoformat()  # Fotos behalten den Tag, an dem sie gespeichert wurden
    assert m["items"] == [{"name": "Milch", "qty": 2.0, "price": "2.58"}]
    assert m["extracted"]["merchant"] == "BILLA AG"
    assert m["ai"]["provider"].startswith("OVHcloud") and m["ai"]["model"] == "Qwen2.5-VL-72B-Instruct"
    assert set(m["ai"]) == {"provider", "model", "fields", "at"}  # keine Inhalte
    assert d["text"].startswith("BlLLA\nSUMME 28,45") and d["text"].endswith("SUMME 23,45")
    assert ai_vision.AI_TEXT_MARK.strip() in d["text"]


def test_worker_partial_ai_keeps_ocr_values(app, admin, fake_ocr):
    setup_ai(app, lambda m, u, b: reply({"merchant": "BILLA AG", "date": "1970-01-01", "total": None}))
    m = upload(app, admin)["meta"]
    assert m["merchant"] == "BILLA AG"
    assert m["extracted"]["date"] == "2026-11-03" and m["amount"] == "28.45"  # ungültig bzw. leer: OCR-Wert
    assert m["ai"]["fields"] == ["merchant"]


def test_rksv_overrides_ai(app, admin, fake_ocr, monkeypatch):
    monkeypatch.setattr(rksv, "scan", lambda contents: {"date": "2026-12-01", "amount": "13.80", "receipt_no": "4711",
                                                        "cash_register": "K1", "datetime": "2026-12-01T10:11:12",
                                                        "vat": {}})
    setup_ai(app, lambda m, u, b: reply(GOOD))
    m = upload(app, admin)["meta"]
    assert m["extracted"]["date"] == "2026-12-01" and m["amount"] == "13.80"
    assert m["merchant"] == "BILLA AG"
    assert "date" not in m["ai"]["fields"] and "amount" not in m["ai"]["fields"]


def test_private_not_sent_unless_enabled(app, admin, fake_ocr):
    rec = setup_ai(app, lambda m, u, b: reply(GOOD))
    m = upload(app, admin, "private")["meta"]
    assert rec.calls == [] and "ai" not in m and m["merchant"] == "BlLLA"
    rec = setup_ai(app, lambda m, u, b: reply(GOOD), include_private=True)
    m = upload(app, admin, "private")["meta"]
    assert len(rec.calls) == 1 and m["merchant"] == "BILLA AG"


@pytest.mark.parametrize("change", ["private", "delete"])
def test_change_during_ocr_is_not_sent(app, admin, fake_ocr, monkeypatch, change):
    """Während der Texterkennung auf „nur für mich“ gestellt oder gelöscht: nichts geht an den Anbieter."""
    started, changed = threading.Event(), threading.Event()

    def slow(contents, **_):
        started.set()
        assert changed.wait(30)
        return "BlLLA\nSUMME 28,45"

    monkeypatch.setattr(ocr, "recognize", slow)
    rec = setup_ai(app, lambda m, u, b: reply(GOOD))
    url = f"/api/docs/{admin.upload('shared').json()['id']}"
    assert started.wait(30)
    r = admin.client.delete(url) if change == "delete" else admin.client.patch(url, json={"visibility": "private"})
    changed.set()
    assert r.status_code == 200, r.text
    app.state.ctx.ocr.wait(120)
    assert rec.calls == []


def test_change_during_a_request_stops_the_next_one(app, admin, fake_ocr):
    """Hängt der erste Anbieter, darf der zweite einen inzwischen privaten Beleg nicht mehr bekommen."""
    def first_fails(model, url, body):
        r = admin.client.patch(doc_url, json={"visibility": "private"})
        assert r.status_code == 200, r.text
        return httpx.Response(503)

    rec = setup_ai(app, first_fails, enabled=False)
    doc_url = f"/api/docs/{admin.upload('shared').json()['id']}"
    app.state.ctx.ocr.wait(120)
    cfg = config()
    next(p for p in cfg["providers"] if p["id"] == "mistral")["models"] = ["eins", "zwei"]
    app.state.ctx.settings_store.set(ai_vision.SETTINGS_KEY, cfg)
    assert admin.client.post(f"{doc_url}/ocr").status_code == 200
    app.state.ctx.ocr.wait(120)
    assert len(rec.calls) == 1


def test_lone_surrogates_from_ai_are_cleaned(app, admin, fake_ocr):
    setup_ai(app, lambda m, u, b: reply({**GOOD, "merchant": "Foo \ud800 GmbH", "text": "Foo \ud800"}))
    d = upload(app, admin)
    assert d["ocr_status"] == "done" and d["meta"]["merchant"] == "Foo ? GmbH" and d["text"].endswith("Foo ?")


def test_disabled_sends_nothing(app, admin, fake_ocr):
    rec = setup_ai(app, lambda m, u, b: reply(GOOD), enabled=False)
    m = upload(app, admin)["meta"]
    assert rec.calls == [] and "ai" not in m


def test_ai_failure_keeps_ocr_result(app, admin, fake_ocr):
    def boom(model, url, body):
        raise httpx.ConnectError("weg")

    setup_ai(app, boom)
    d = upload(app, admin)
    assert d["ocr_status"] == "done"
    assert d["meta"]["merchant"] == "BlLLA" and d["meta"]["amount"] == "28.45" and "ai" not in d["meta"]


def test_ai_crash_keeps_ocr_result(app, admin, fake_ocr, monkeypatch):
    def crash(*a, **kw):
        raise RuntimeError("unerwartet")

    monkeypatch.setattr(ai_vision, "recognize", crash)
    app.state.ctx.settings_store.set(ai_vision.SETTINGS_KEY, config())
    d = upload(app, admin)
    assert d["ocr_status"] == "done" and d["meta"]["amount"] == "28.45"


def test_refresh_keeps_ai_fields(app, admin, fake_ocr, monkeypatch):
    setup_ai(app, lambda m, u, b: reply(GOOD))
    d = upload(app, admin)
    c = app.state.ctx
    seen = {}

    def reextract(text, people=()):
        seen["text"] = text
        return dict(OCR_FOUND, items=[])

    monkeypatch.setattr(extract, "extract", reextract)
    monkeypatch.setattr(extract, "VERSION", extract.VERSION + 1)
    with c.db.connect() as conn:
        row = conn.execute("SELECT wrapped_key FROM documents WHERE id=?", (d["id"],)).fetchone()
    from app import crypto
    dek = crypto.decrypt(c.family_key, row["wrapped_key"], f"doc/{d['id']}/key")
    c.ocr.refresh(d["id"], dek)
    c.ocr.wait(60)
    m = admin.client.get(f"/api/docs/{d['id']}").json()["meta"]
    assert ai_vision.AI_TEXT_MARK.strip() not in seen["text"]  # nur der lokale Text wird neu ausgewertet
    assert m["merchant"] == "BILLA AG" and m["amount"] == "23.45" and m["items"][0]["name"] == "Milch"


def test_pdfs_are_sent_as_images(app, admin, fake_ocr):
    """Auch PDFs mit Textebene gehen an die KI (Logo oft nur Bild, oben steht der Empfänger)."""
    from app.ocr_worker import OcrWorker

    text_pdf = (pytest.importorskip("pathlib").Path(__file__).parent / "fixtures_logo_bon.pdf").read_bytes()
    imgs = OcrWorker._ai_images([("application/pdf", text_pdf)])
    if shutil.which("pdftoppm"):
        assert len(imgs) == 1 and imgs[0][:2] == bytes([255, 216])
    assert len(OcrWorker._ai_images([("image/jpeg", jpeg_bytes())] * 6)) == ai_vision.MAX_PAGES


# ---------------------------------------------------------------- Einstellungen
def test_settings_never_return_keys(app, admin):
    r = admin.client.get("/api/ai-settings")
    assert r.status_code == 200
    cfg = r.json()
    assert cfg["enabled"] is False and cfg["include_private"] is False
    assert [p["id"] for p in cfg["providers"]] == ["ovh", "mistral", "custom"]
    body = {"enabled": True, "include_private": False, "providers": [
        {"id": "mistral", "enabled": True, "base_url": "https://api.mistral.ai/v1", "models": ["mistral-small-latest"],
         "api_key": "sk-supergeheim"},
        {"id": "ovh", "enabled": False, "base_url": "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
         "models": ["Qwen2.5-VL-72B-Instruct"]},
        {"id": "custom", "enabled": False, "base_url": "", "models": []}]}
    r = admin.client.put("/api/ai-settings", json=body)
    assert r.status_code == 200, r.text
    assert "sk-supergeheim" not in r.text
    r = admin.client.get("/api/ai-settings")
    assert "sk-supergeheim" not in r.text
    provs = r.json()["providers"]
    assert [p["id"] for p in provs] == ["mistral", "ovh", "custom"]  # Reihenfolge gespeichert
    assert provs[0]["has_key"] is True and "api_key" not in provs[0]
    # leerer Schlüssel = unverändert
    body["providers"][0].pop("api_key")
    admin.client.put("/api/ai-settings", json=body)
    stored = app.state.ctx.settings_store.get(ai_vision.SETTINGS_KEY)
    assert stored["providers"][0]["api_key"] == "sk-supergeheim"
    body["providers"][0]["clear_key"] = True
    body["enabled"] = False
    assert admin.client.put("/api/ai-settings", json=body).json()["providers"][0]["has_key"] is False


def test_settings_validation(app, admin):
    bad = {"enabled": False, "providers": [{"id": "custom", "enabled": True, "base_url": "ftp://x", "models": ["m"]}]}
    assert admin.client.put("/api/ai-settings", json=bad).status_code == 400
    bad = {"enabled": False, "providers": [{"id": "ovh", "enabled": True, "base_url": "http://evil", "models": ["m"]}]}
    assert admin.client.put("/api/ai-settings", json=bad).status_code == 400
    assert admin.client.put("/api/ai-settings", json={"providers": [{"id": "x"}]}).status_code == 422
    # Einschalten nur mit brauchbarem Anbieter
    none = {"enabled": True, "providers": [{"id": "ovh", "enabled": False, "base_url": "https://a.b/v1", "models": ["m"]},
                                           {"id": "mistral", "enabled": True, "base_url": "https://api.mistral.ai/v1",
                                            "models": ["m"]}]}
    assert admin.client.put("/api/ai-settings", json=none).status_code == 400


def test_settings_admin_only(app, family):
    _, anna = family
    assert anna.client.get("/api/ai-settings").status_code == 403
    assert anna.client.put("/api/ai-settings", json={"enabled": True}).status_code == 403
    assert anna.client.post("/api/ai-settings/test").status_code == 403


def test_connection_test_endpoint(app, admin):
    def handler(model, url, body):
        if model == "Qwen2.5-VL-72B-Instruct":
            return httpx.Response(429)
        return reply({"merchant": "TESTBON", "total": "12.34", "currency": "EUR"})

    setup_ai(app, handler)
    res = admin.client.post("/api/ai-settings/test").json()["results"]
    assert [(r["model"], r["ok"]) for r in res] == [
        ("Qwen2.5-VL-72B-Instruct", False), ("qwen3-vl-30b-a3b", True), ("mistral-small-latest", True)]
    assert res[0]["error"].startswith("Limit") and res[1]["read_ok"] is True
    assert "geheim" not in json.dumps(res)


def test_list_models_vision_first():
    payload = {"object": "list", "data": [
        {"id": "mistral-large-latest", "capabilities": {"completion_chat": True, "vision": False}},
        {"id": "pixtral-large-latest", "capabilities": {"completion_chat": True, "vision": True}},
        {"id": "mistral-embed", "capabilities": {"completion_chat": False, "vision": False}},
        {"id": "open-mistral-7b", "capabilities": {"completion_chat": True}, "deprecation": "2025-03-30"},
        {"id": "mistral-small-latest", "capabilities": {"completion_chat": True, "vision": True}},
        {"id": "kaputt mit leerzeichen"}]}
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        return httpx.Response(200, json=payload)

    p = {"id": "mistral", "base_url": "https://api.mistral.ai/v1", "api_key": "sk-x"}
    models = ai_vision.list_models(p, transport=httpx.MockTransport(handler))
    assert [m["id"] for m in models] == ["mistral-small-latest", "pixtral-large-latest", "mistral-large-latest"]
    assert models[0]["vision"] is True and models[-1]["vision"] is False
    assert seen == {"auth": "Bearer sk-x", "url": "https://api.mistral.ai/v1/models"}
    bad = httpx.MockTransport(lambda r: httpx.Response(401))
    with pytest.raises(ai_vision.AiError):
        ai_vision.list_models(p, transport=bad)


def test_models_route_admin_only(app, admin):
    app.state.ctx.ocr.ai_transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"data": [{"id": "qwen-vl", "capabilities": {"vision": True}}]}))
    r = admin.client.get("/api/ai-settings/models/ovh")
    assert r.status_code == 200 and r.json()["models"][0]["id"] == "qwen-vl"
    assert admin.client.get("/api/ai-settings/models/gibtsnicht").status_code == 404


def test_usage_is_counted(app, admin, fake_ocr):
    def handler(m, u, b):
        resp = reply(GOOD)
        body = json.loads(resp.content)
        body["usage"] = {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500}
        return httpx.Response(200, json=body)

    setup_ai(app, handler)
    upload(app, admin)
    usage = admin.client.get("/api/ai-settings").json()["usage"]
    assert len(usage) == 1
    assert usage[0]["requests"] == 1 and usage[0]["prompt"] == 1200 and usage[0]["completion"] == 300
    assert usage[0]["provider"].startswith("OVHcloud")


def test_ocr_model_uses_ocr_endpoint():
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((str(request.url), body))
        ann = {k: GOOD[k] for k in ("merchant", "date", "total", "currency")}
        return httpx.Response(200, json={"model": body["model"], "usage_info": {"pages_processed": 1},
                                         "document_annotation": json.dumps(ann),
                                         "pages": [{"index": 0, "markdown": "BILLA AG\nSUMME 23,45"}]})

    cfg = {"enabled": True, "providers": [{"id": "mistral", "enabled": True, "api_key": "k",
                                           "models": ["mistral-ocr-latest"]}]}
    res = ai_vision.recognize([ai_vision.test_image()], cfg, transport=httpx.MockTransport(handle))
    url, body = seen[0]
    assert url == "https://api.mistral.ai/v1/ocr"
    assert body["document"]["type"] == "image_url" and body["document"]["image_url"].startswith("data:image/jpeg;base64,")
    assert body["document_annotation_format"]["type"] == "json_schema"
    assert '"text"' not in body["document_annotation_prompt"]
    assert res["merchant"] == "BILLA AG" and res["amount"] == "23.45" and "SUMME" in res["text"]

    seen.clear()
    ai_vision.recognize([ai_vision.test_image()] * 2, cfg, transport=httpx.MockTransport(handle))
    assert seen[0][1]["document"]["document_url"].startswith("data:application/pdf;base64,")


def test_list_models_keeps_ocr_model():
    data = {"data": [{"id": "mistral-ocr-latest", "capabilities": {"completion_chat": False}},
                     {"id": "mistral-embed", "capabilities": {"completion_chat": False}}]}
    models = ai_vision.list_models({"base_url": "https://x/v1"}, httpx.MockTransport(lambda r: httpx.Response(200, json=data)))
    assert [m["id"] for m in models] == ["mistral-ocr-latest"]


# ---------------------------------------------------------------- bösartige Antworten
@pytest.mark.parametrize("content", [
    "{" * 800_000, "x" + " " * 200_000 + "x", "```" + " " * 200_000 + "x",
    '{"total": "' + "1" * 100_000 + 'x"}', 'x {"total": "' + "1" * 100_000 + 'x"}'])
def test_malicious_reply_does_not_block_text_recognition(content):
    """Es gibt nur einen Thread für die Texterkennung: die Auswertung darf nicht quadratisch dauern."""
    start = time.monotonic()
    rec = Recorder(lambda model, url, body: reply(content))
    ai_vision.recognize([jpeg_bytes()], config(), transport=rec.transport)
    assert time.monotonic() - start < 5


def test_json_after_text_with_braces_is_still_found():
    assert ai_vision._json_object('Felder {a} und {b}:\n```json\n{"total": "1.00"}\n```') == {"total": "1.00"}
    assert ai_vision._json_object('```json\n{"total": "1.00"}\n```\n') == {"total": "1.00"}


def _ask_with(response) -> str:
    with httpx.Client(transport=Recorder(lambda model, url, body: response).transport) as http:
        return ai_vision._ask(http, config()["providers"][0], "m", [b"x"], "p")


def test_reply_is_limited_in_size_and_time(monkeypatch):
    def endless():
        for _ in range(200):
            yield b" " * 65536
        raise AssertionError("liest ohne Grenze weiter")

    with pytest.raises(ai_vision.AiError, match="Unerwartete Antwort"):
        _ask_with(httpx.Response(200, content=endless()))

    def slow():
        for _ in range(100):
            time.sleep(0.05)
            yield b" "

    monkeypatch.setattr(ai_vision, "MAX_REPLY_TIME", 0.3)
    with pytest.raises(ai_vision.AiError, match="Zeitüberschreitung"):
        _ask_with(httpx.Response(200, content=slow()))


def test_dripping_response_headers_end_and_the_next_provider_is_asked(monkeypatch):
    srv = socket.create_server(("127.0.0.1", 0))

    def drip():
        with srv, srv.accept()[0] as conn:
            try:
                conn.sendall(b"HTTP/1.1 200 OK\r\nX-Lang: ")
                while True:
                    conn.sendall(b"a")
                    time.sleep(0.05)
            except OSError:
                pass  # der Client hat aufgelegt

    threading.Thread(target=drip, daemon=True).start()
    monkeypatch.setattr(ai_vision, "MAX_REPLY_TIME", 0.5)
    cfg = config()
    cfg["providers"][0]["base_url"] = f"http://127.0.0.1:{srv.getsockname()[1]}/v1"
    asked = []
    real = ai_vision._ask

    def ask(http, p, model, images, prompt):
        asked.append(p["id"])
        return real(http, p, model, images, prompt) if len(asked) == 1 else "{}"

    monkeypatch.setattr(ai_vision, "_ask", ask)
    start = time.monotonic()
    ai_vision.recognize([jpeg_bytes()], cfg)
    assert time.monotonic() - start < 5 and len(asked) > 1


def test_time_limit_does_not_write_into_other_files(tmp_path, monkeypatch):
    """Ein geschlossener Socket gibt seine Nummer sofort frei; OpenSSL schriebe in die nächste geöffnete Datei."""
    import ssl
    from datetime import datetime, timedelta, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False).sign(key, hashes.SHA256()))
    pem = tmp_path / "server.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(pem)
    srv = socket.create_server(("127.0.0.1", 0))

    def drip():
        try:
            with srv, server.wrap_socket(srv.accept()[0], server_side=True) as conn:
                conn.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                while True:
                    conn.sendall(b" ")
                    time.sleep(0.2)
        except OSError:
            pass  # der Client hat aufgelegt

    threading.Thread(target=drip, daemon=True).start()
    done, files = threading.Event(), []

    def work():
        while not done.wait(0.005):
            files.append(open(tmp_path / f"{len(files)}.db", "w+b"))
            files[-1].write(b"x" * 100)
            files[-1].flush()
            files[-1].seek(0)

    other = threading.Thread(target=work)
    monkeypatch.setattr(ai_vision, "MAX_REPLY_TIME", 0.5)
    other.start()
    start = time.monotonic()
    try:
        with httpx.Client(verify=ssl.create_default_context(cafile=pem), timeout=5) as http:
            with pytest.raises(ai_vision.AiError, match="Zeitüberschreitung"):
                ai_vision._fetch(http, "GET", f"https://localhost:{srv.getsockname()[1]}/", headers={})
        assert time.monotonic() - start < 3
        time.sleep(0.1)
    finally:
        done.set()
        other.join()
        for f in files:
            f.close()
    assert files and all((tmp_path / f"{i}.db").read_bytes() == b"x" * 100 for i in range(len(files)))


def test_reply_cut_off_by_the_time_limit_is_not_used(monkeypatch):
    srv = socket.create_server(("127.0.0.1", 0))

    def pause():
        with srv, srv.accept()[0] as conn:
            conn.recv(65536)
            conn.sendall(b"HTTP/1.1 200 OK\r\n\r\n{}")  # ohne Längenangabe: Ende = Verbindung getrennt
            conn.recv(1)

    threading.Thread(target=pause, daemon=True).start()
    monkeypatch.setattr(ai_vision, "MAX_REPLY_TIME", 0.5)
    with httpx.Client(timeout=5) as http, pytest.raises(ai_vision.AiError, match="Zeitüberschreitung"):
        ai_vision._fetch(http, "GET", f"http://127.0.0.1:{srv.getsockname()[1]}/", headers={})


def test_compressed_reply_is_refused_without_unpacking():
    """Wenige KB blähen sich zu vielen GB auf."""
    import gzip
    read = []

    def body():
        read.append(1)
        yield gzip.compress(json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode())

    with pytest.raises(ai_vision.AiError, match="Unerwartete Antwort"):
        _ask_with(httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=body()))
    assert not read


def test_too_large_reply_tries_the_next_provider():
    big = httpx.Response(200, content=b" " * (ai_vision.MAX_REPLY + 1))
    rec = Recorder(lambda model, url, body: big if "ovh" in url else reply(GOOD))
    assert ai_vision.recognize([jpeg_bytes()], config(), transport=rec.transport)["provider"] == "Mistral AI"
