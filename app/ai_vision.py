"""KI-Erkennung (optional): Belegbild an ein Vision-Sprachmodell eines EU-Anbieters senden.

Zusätzlich zur lokalen Texterkennung (Tesseract) kann der OCR-Auftrag das Bild an einen
kostenlosen Anbieter mit OpenAI-kompatibler Chat-Completions-Schnittstelle schicken.
Das Modell liefert Händler, Datum, Betrag, Art, Einzelposten und den vollständigen Text als JSON.

Anbieter und Modelle werden der Reihe nach probiert: Antwortet ein Modell mit 429 (Limit),
5xx, Zeitüberschreitung, 401/403 (Schlüssel) oder 402 (nicht kostenlos), kommt das nächste
Modell bzw. der nächste Anbieter. Bilddaten und Schlüssel werden nie protokolliert.
"""
from __future__ import annotations

import base64
import io
import itertools
import json
import logging
import re
import socket
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import httpx
from PIL import Image, ImageOps

from . import textsafe
from .extract import DEPOSIT, bounded, guess_type, is_deposit_slip, is_refund
log = logging.getLogger("slipsnap.ai")

SETTINGS_KEY = "ai_vision"
TIMEOUT = httpx.Timeout(60.0, connect=15.0)
MAX_SIDE = 1600
JPEG_QUALITY = 85
MAX_PAGES = 4
MAX_TEXT = 20000
MAX_REPLY = 5 * 1024 * 1024  # Antwort eines Anbieters in Byte
MAX_REPLY_TIME = 180  # Sekunden: TIMEOUT gilt nur je Datenpaket, eine tröpfelnde Antwort hielte die Texterkennung auf
MAX_ITEMS = 200
COOLDOWN = 60  # Sekunden Pause für ein Modell nach 429 ohne Retry-After
# Trennzeile zwischen lokal erkanntem Text und KI-Text im gespeicherten Volltext
AI_TEXT_MARK = "\n\n[KI-Erkennung]\n"

PRESETS: list[dict] = [
    {"id": "ovh", "name": "OVHcloud AI Endpoints (anonym, gratis)",
     "base_url": "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
     "models": ["Qwen2.5-VL-72B-Instruct", "qwen3-vl-30b-a3b"], "needs_key": False, "enabled": True,
     "note": "Ohne Konto und kostenlos, französischer Anbieter, laut OVH kein Training mit den Daten. Eine OVH-Seite nennt den Gratis-Modus allerdings „weltweit (nicht EU)“ – der Verarbeitungsort ist nicht eindeutig belegt. Limit: 2 Anfragen pro Minute und Modell, "
             "danach wird das nächste Modell bzw. der nächste Anbieter verwendet."},
    {"id": "mistral", "name": "Mistral AI", "base_url": "https://api.mistral.ai/v1",
     "models": ["mistral-small-latest"], "needs_key": True, "enabled": False,
     "note": "Französischer Anbieter, API-Schlüssel nötig (gratis „Experiment“-Plan oder bezahlt). Das Modell ist "
             "aus der Liste des Anbieters wählbar, auch das OCR-Modell (mistral-ocr-latest). Fehler 402 heißt: kein Guthaben bzw. Plan erlaubt es nicht, "
             "der Anbieter wird dann übersprungen."},
    {"id": "custom", "name": "Eigener Anbieter (OpenAI-kompatibel)", "base_url": "",
     "models": [], "needs_key": False, "enabled": False,
     "note": "Beliebiger Dienst mit OpenAI-kompatibler Schnittstelle (/chat/completions). "
             "Nur Anbieter im EU-Raum verwenden."},
]
PRESET_IDS = [p["id"] for p in PRESETS]

DOC_TYPES = ["Kassenbon", DEPOSIT, "Rechnung", "Vertrag", "Versicherung", "Behörde", "Bank", "Garantie", "Gesundheit",
             "Urkunde", "Sonstiges"]

PROMPT = """Du bekommst das Foto bzw. den Scan eines Belegs (Kassenbon, Rechnung oder anderes Dokument), \
eventuell mehrere Seiten. Lies den Beleg genau und antworte ausschließlich mit einem JSON-Objekt, ohne Erklärungen:
{{
  "merchant": Name des Geschäfts bzw. der Firma, wie aufgedruckt (Rechtsform wie „GmbH“ oder „KG“ \
darf bleiben, keine Adresse, kein Slogan), sonst null,
  "date": Kauf- bzw. Rechnungsdatum als "JJJJ-MM-TT", sonst null,
  "total": tatsächlich bezahlter Endbetrag als Text mit Dezimalpunkt, z. B. "123.45", sonst null,
  "currency": Währung als ISO-Code, z. B. "EUR",
  "doc_type": eine dieser Arten, falls eindeutig: {types}; sonst null ("Pfandbon" nur für den Bon eines \
Leergutautomaten, auch „Leergutbon“ genannt, nie für einen Einkauf mit Pfand),
  "items": Liste der Einzelposten [{{"name": Text, "qty": Zahl, "price": Gesamtpreis der Zeile als "1.23", Rabatte negativ}}], \
leer wenn keine,
  "text": der vollständige aufgedruckte Text, Zeile für Zeile, mit \\n getrennt
}}
Nichts erfinden: Was nicht lesbar ist, ist null."""

_cooldown: dict[tuple[str, str], float] = {}
_cool_lock = threading.Lock()
_last: dict[str, dict] = {}  # letztes Ergebnis je Anbieter (nur Status, für die Einstellungen)


class AiError(Exception):
    pass


def reset_cooldowns() -> None:
    with _cool_lock:
        _cooldown.clear()
        _last.clear()


def _note(pid: str, model: str, error: str | None) -> None:
    with _cool_lock:
        _last[pid] = {"model": model, "error": error,
                      "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def last_status() -> dict:
    with _cool_lock:
        return {k: dict(v) for k, v in _last.items()}


# ---------------------------------------------------------------- Einstellungen
def default_config() -> dict:
    return {"enabled": False, "include_private": False,
            "providers": [{"id": p["id"], "enabled": p["enabled"], "base_url": p["base_url"],
                           "models": list(p["models"]), "api_key": ""} for p in PRESETS]}


def normalize(cfg: dict | None) -> dict:
    """Gespeicherte Einstellungen mit den Vorgaben ergänzen (neue Anbieter, fehlende Felder)."""
    base = default_config()
    cfg = cfg or {}
    out = {"enabled": bool(cfg.get("enabled")), "include_private": bool(cfg.get("include_private"))}
    stored = {p.get("id"): p for p in cfg.get("providers") or [] if p.get("id") in PRESET_IDS}
    order = [pid for pid in (p.get("id") for p in cfg.get("providers") or []) if pid in stored]
    order += [pid for pid in PRESET_IDS if pid not in order]
    defaults = {p["id"]: p for p in base["providers"]}
    out["providers"] = [{**defaults[pid], **stored.get(pid, {})} for pid in order]
    return out


def preset(pid: str) -> dict:
    return next(p for p in PRESETS if p["id"] == pid)


def public_config(cfg: dict) -> dict:
    """Für die Oberfläche: ohne Schlüssel, nur ob einer gespeichert ist."""
    cfg = normalize(cfg)
    return {"enabled": cfg["enabled"], "include_private": cfg["include_private"],
            "providers": [{"id": p["id"], "name": preset(p["id"])["name"], "note": preset(p["id"])["note"],
                           "needs_key": preset(p["id"])["needs_key"], "enabled": bool(p.get("enabled")),
                           "base_url": p.get("base_url") or "", "models": list(p.get("models") or []),
                           "has_key": bool(p.get("api_key")), "last": last_status().get(p["id"])}
                          for p in cfg["providers"]]}


def usable(p: dict) -> bool:
    return bool(p.get("enabled") and p.get("base_url") and p.get("models")
                and (p.get("api_key") or not preset(p["id"])["needs_key"]))


# ---------------------------------------------------------------- Bilder
def prepare_image(data: bytes) -> bytes | None:
    """Auf höchstens MAX_SIDE Pixel lange Seite verkleinern, als JPEG (Qualität 85)."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=JPEG_QUALITY)
            return buf.getvalue()
    except Exception:  # noqa: BLE001 – unlesbares Bild: einfach weglassen
        return None


# ---------------------------------------------------------------- Antwort auswerten
def _json_object(content: str) -> dict | None:
    s = (content or "").strip()
    s = re.sub(r"^```[a-zA-Z]*", "", s).removesuffix("```").strip()
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        pass
    # Begleittext rund um das Objekt: nur wenige Anläufe, jeder kann den ganzen Rest lesen
    for m in itertools.islice(re.finditer(r"\{", s), 50):
        try:
            obj, _ = json.JSONDecoder().raw_decode(s, m.start())
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    return None


def _str(v, cap: int) -> str | None:
    if not isinstance(v, str):
        return None
    v = re.sub(r"\s+", " ", v).strip()
    return v[:cap] if v and v.lower() not in {"null", "none", "unbekannt", "n/a"} else None


def parse_amount(v, negative: bool = False) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        s = str(v)
    elif isinstance(v, str) and len(v) <= 100:
        s = re.sub(r"(?i)\s|€|eur|[A-Z]{3}$|^[A-Z]{3}", "", v.strip())
        if not re.fullmatch(r"-?[\d.,]*\d[\d.,]*", s):
            return None
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
        elif "," in s:
            s = s.replace(",", ".")
    else:
        return None
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or (d < 0 and not negative) or abs(d) >= Decimal(10) ** 9:
        return None
    return d.quantize(Decimal("0.01")) + 0  # aus -0.00 wird 0.00


def parse_date(v, today: date | None = None) -> str | None:
    if not isinstance(v, str):
        return None
    try:
        d = date.fromisoformat(v.strip()[:10])
    except ValueError:
        return None
    today = today or date.today()
    return d.isoformat() if date(1990, 1, 1) <= d <= today + timedelta(days=1) else None


def validate(raw: dict, doc_types: list[str] | None = None, today: date | None = None) -> dict:
    """Antwort des Modells prüfen. Ungültige Werte werden None, nicht geraten."""
    raw = textsafe.clean_all(raw)
    cur = raw.get("currency")
    cur = cur.strip().upper() if isinstance(cur, str) and re.fullmatch(r"\s*[A-Za-z]{3}\s*", cur) else None
    if cur is None and isinstance(raw.get("currency"), str) and raw["currency"].strip() == "€":
        cur = "EUR"
    types = doc_types or DOC_TYPES
    dt = raw.get("doc_type")
    dt = next((t for t in types if isinstance(dt, str) and t.lower() == dt.strip().lower()), None)
    items = []
    raw_items = raw.get("items") if isinstance(raw.get("items"), list) else []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        name, price = _str(it.get("name"), 80), parse_amount(it.get("price"), negative=True)  # Rabatte
        if not name or price is None:
            continue
        qty = it.get("qty")
        try:
            qty = float(qty) if qty is not None and not isinstance(qty, bool) else 1.0
        except (TypeError, ValueError):
            qty = 1.0
        if not 0 < qty < 100000:
            qty = 1.0
        items.append({"name": name, "qty": qty, "price": f"{price:.2f}"})
        if len(items) >= MAX_ITEMS:
            break
    text = raw.get("text")
    if isinstance(text, list):
        text = "\n".join(str(t) for t in text)
    text = text.replace("\r\n", "\n").strip()[:MAX_TEXT] if isinstance(text, str) else ""
    if is_deposit_slip("", bounded(text), items):
        dt = DEPOSIT
    elif dt == DEPOSIT:
        dt = None  # der Text belegt es nicht: vielleicht ein Einkauf, auf dem Pfand nur eine Zeile ist
    total = parse_amount(raw.get("total"), negative=True)
    if total and is_refund(bounded(text), abs(total)):
        total = -abs(total)
    elif total and dt == DEPOSIT:
        total = abs(total)  # das Minus kommt von der Art
    elif total is not None and total < 0:
        total = None
    return {
        "merchant": _str(raw.get("merchant"), 100),
        "date": parse_date(raw.get("date"), today),
        "amount": f"{total:.2f}" if total is not None else None,
        "currency": (cur or "EUR") if total is not None else None,
        "doc_type": dt,
        "items": items,
        "text": text,
    }


def merge(found: dict, ai: dict, text: str = "") -> tuple[dict, list[str]]:
    """KI-Werte bevorzugen, wo vorhanden und gültig; sonst die der lokalen Erkennung (text: was sie gelesen hat).
    Liefert das Ergebnis und die Namen der Felder, die von der KI stammen."""
    out = dict(found)
    used = []
    for key in ("merchant", "date", "doc_type"):
        if ai.get(key):
            out[key] = ai[key]
            used.append(key)
    if ai.get("amount"):
        refund = found.get("amount") == f"-{ai['amount']}"  # Gutschrift: das Vorzeichen hat die lokale Erkennung geprüft
        out["amount"], out["currency"] = found["amount"] if refund else ai["amount"], ai.get("currency") or "EUR"
        used += ["amount", "currency"]
    if ai.get("items"):
        out["items"] = ai["items"]
        used.append("items")
    if DEPOSIT in (found.get("doc_type"), ai.get("doc_type")):
        ai_text = bounded(ai.get("text") or "")
        if is_deposit_slip(bounded(text), ai_text, ai.get("items") or []):
            out["doc_type"] = DEPOSIT  # so nennt sich der Bon selbst, das schlägt die Einschätzung der KI
        elif out["doc_type"] == DEPOSIT:
            out["doc_type"] = guess_type(ai_text if ai.get("doc_type") != DEPOSIT else text) or "Kassenbon"
        if out["doc_type"] != ai.get("doc_type"):
            used = [f for f in used if f != "doc_type"]
    return out, used


# ---------------------------------------------------------------- Anfrage
def _cooling(pid: str, model: str) -> bool:
    with _cool_lock:
        until = _cooldown.get((pid, model))
        return until is not None and until > time.monotonic()


def _cool(pid: str, model: str, retry_after: str | None) -> None:
    try:
        wait = min(max(float(retry_after), 1.0), 600.0) if retry_after else COOLDOWN
    except ValueError:
        wait = COOLDOWN
    with _cool_lock:
        _cooldown[(pid, model)] = time.monotonic() + wait


def _ask(http: httpx.Client, p: dict, model: str, images: list[bytes], prompt: str) -> str:
    """Eine Anfrage; liefert den Antworttext oder wirft AiError (mit kurzer Meldung ohne Inhalte)."""
    if is_ocr_model(model):
        return _ask_ocr(http, p, model, images, prompt)
    content = [{"type": "text", "text": prompt}] + [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(img).decode()}}
        for img in images]
    body = {"model": model, "messages": [{"role": "user", "content": content}], "temperature": 0,
            "max_tokens": 4096, "response_format": {"type": "json_object"}}
    r = _post(http, p, model, "/chat/completions", body)
    try:
        data = r.json()
        content = data["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise AiError("Unerwartete Antwort") from exc
    _count_usage(p["id"], model, data.get("usage"))
    return content


# ---------------------------------------------------------------- OCR-Modelle (Mistral)
# Mistrals OCR-Modelle (z. B. mistral-ocr-latest) laufen nicht über /chat/completions, sondern
# über POST /v1/ocr. Text kommt seitenweise als Markdown, die Felder über document_annotation
# (JSON-Schema). Aufbau laut offiziellem Mistral-SDK (OCRRequest/OCRResponse).
OCR_FIELDS = {
    "merchant": {"type": ["string", "null"], "description": "Name des Geschäfts bzw. der Firma wie aufgedruckt, keine Adresse"},
    "date": {"type": ["string", "null"], "description": "Kauf- bzw. Rechnungsdatum als JJJJ-MM-TT"},
    "total": {"type": ["string", "null"], "description": "tatsächlich bezahlter Endbetrag mit Dezimalpunkt, z. B. 123.45"},
    "currency": {"type": ["string", "null"], "description": "Währung als ISO-Code, z. B. EUR"},
    "doc_type": {"type": ["string", "null"], "description": "Art des Dokuments"},
    "items": {"type": "array", "description": "Einzelposten", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "qty": {"type": ["number", "null"]}, "price": {"type": ["string", "null"]}}}},
}


def is_ocr_model(model: str) -> bool:
    return "ocr" in (model or "").lower()


def _ocr_document(images: list[bytes]) -> dict:
    if len(images) == 1:
        return {"type": "image_url", "image_url": "data:image/jpeg;base64," + base64.b64encode(images[0]).decode()}
    pages = [Image.open(io.BytesIO(b)).convert("RGB") for b in images]
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:], resolution=150)
    return {"type": "document_url", "document_url": "data:application/pdf;base64," + base64.b64encode(buf.getvalue()).decode()}


def _fetch(http: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    """Anfrage mit begrenzter Antwort (Größe und Dauer): Es gibt nur einen Thread für die Texterkennung."""
    late, sockets = threading.Event(), []

    def cut() -> None:
        # Nur trennen, nicht schließen: Geschlossen bekäme sofort eine andere Datei die Nummer des Sockets, und OpenSSL
        # schriebe noch einmal hinein. Das Trennen weckt den lesenden Thread, der dann selbst schließt.
        try:
            socket.socket.shutdown(sockets[-1], socket.SHUT_RDWR)
        except (IndexError, OSError):
            pass  # noch nicht oder nicht mehr verbunden

    def stop() -> None:
        late.set()
        cut()

    def trace(event: str, info: dict) -> None:
        if event.endswith((".connect_tcp.complete", ".start_tls.complete")):
            sockets.append(info["return_value"].get_extra_info("socket"))
            if late.is_set():
                cut()

    # Unkomprimiert: wenige KB könnten sich beim Entpacken zu vielen GB aufblähen, bevor sich etwas zählen lässt.
    # Jede Anfrage mit eigener Verbindung: ``trace`` erfährt nur von neuen
    headers = {**kwargs.pop("headers"), "Accept-Encoding": "identity", "Connection": "close"}
    timer = threading.Timer(MAX_REPLY_TIME, stop)
    timer.daemon = True
    timer.start()
    try:
        with http.stream(method, url, headers=headers, extensions={"trace": trace}, **kwargs) as r:
            if r.headers.get("content-encoding", "identity").lower() != "identity":
                raise AiError("Unerwartete Antwort")
            data = bytearray()
            for chunk in r.iter_bytes():
                data += chunk
                if len(data) > MAX_REPLY:
                    raise AiError("Unerwartete Antwort")
                if late.is_set():
                    break
            if late.is_set():  # ohne Längenangabe sieht das Trennen wie das Ende der Antwort aus
                raise AiError("Zeitüberschreitung")
            keep = {k: v for k, v in r.headers.items() if k in ("content-type", "retry-after")}
            return httpx.Response(r.status_code, headers=keep, content=bytes(data))
    except httpx.HTTPError as exc:
        if late.is_set():
            raise AiError("Zeitüberschreitung") from exc
        raise
    finally:
        timer.cancel()


def _post(http: httpx.Client, p: dict, model: str, path: str, body: dict) -> httpx.Response:
    url = p["base_url"].rstrip("/") + path
    headers = {"Authorization": f"Bearer {p['api_key']}"} if p.get("api_key") else {}
    try:
        r = _fetch(http, "POST", url, json=body, headers=headers)
        if r.status_code == 400 and "response_format" in body and "response_format" in r.text:
            body.pop("response_format")  # nicht jedes Modell kennt den JSON-Modus
            r = _fetch(http, "POST", url, json=body, headers=headers)
    except httpx.TimeoutException as exc:
        raise AiError("Zeitüberschreitung") from exc
    except httpx.HTTPError as exc:
        raise AiError(f"Nicht erreichbar ({type(exc).__name__})") from exc
    if r.status_code == 429:
        _cool(p["id"], model, r.headers.get("retry-after"))
        raise AiError("Limit erreicht (429)")
    if r.status_code == 402:
        raise AiError("Zahlung nötig (402): Guthaben bzw. Plan beim Anbieter prüfen")
    if r.status_code in (401, 403):
        raise AiError(f"Zugriff verweigert ({r.status_code}): API-Schlüssel prüfen")
    if r.status_code != 200:
        raise AiError(f"Fehler {r.status_code}")
    return r


def _ask_ocr(http: httpx.Client, p: dict, model: str, images: list[bytes], prompt: str) -> str:
    """OCR-Modell: liefert ein JSON-Objekt als Text, wie es ein Chat-Modell liefern würde."""
    body = {"model": model, "document": _ocr_document(images),
            "document_annotation_format": {"type": "json_schema", "json_schema": {
                "name": "beleg", "schema": {"type": "object", "properties": OCR_FIELDS}, "strict": False}},
            "document_annotation_prompt": prompt.split("\n  \"text\"")[0]}
    r = _post(http, p, model, "/ocr", body)
    try:
        data = r.json()
        text = "\n\n".join(pg.get("markdown") or "" for pg in data["pages"]).strip()
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise AiError("Unerwartete Antwort") from exc
    fields = _json_object(data.get("document_annotation") or "") or {}
    _count_usage(p["id"], model, None)
    return json.dumps({**fields, "text": text})


# ---------------------------------------------------------------- Verbrauch
# Guthaben liefert kein Anbieter über die normale API (Mistral: nur im Admin-Panel unter Billing).
# SlipSnap zählt deshalb selbst mit: Anfragen und Tokens je Monat, Anbieter und Modell.
USAGE_KEY = "ai_usage"
_usage_store = None
_usage_lock = threading.Lock()


def set_usage_store(store) -> None:
    global _usage_store
    _usage_store = store


def _count_usage(pid: str, model: str, usage) -> None:
    if _usage_store is None:
        return
    u = usage if isinstance(usage, dict) else {}
    tok = lambda k: int(u.get(k)) if isinstance(u.get(k), (int, float)) and u.get(k) >= 0 else 0  # noqa: E731
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    try:
        with _usage_lock:
            data = _usage_store.get(USAGE_KEY, {}) or {}
            e = data.setdefault(month, {}).setdefault(pid, {}).setdefault(model, {"requests": 0, "prompt": 0, "completion": 0})
            e["requests"] += 1
            e["prompt"] += tok("prompt_tokens")
            e["completion"] += tok("completion_tokens")
            for old in sorted(data)[:-13]:  # gut ein Jahr aufheben
                data.pop(old)
            _usage_store.set(USAGE_KEY, data)
    except Exception:  # noqa: BLE001 – Zählen darf die Erkennung nie stören
        log.warning("KI-Verbrauch konnte nicht gespeichert werden")


def usage_summary(store) -> list[dict]:
    """Verbrauch je Monat (neueste zuerst), Anbieter und Modell."""
    data = store.get(USAGE_KEY, {}) or {}
    out = []
    for month in sorted(data, reverse=True):
        for pid, models in data[month].items():
            for model, e in models.items():
                out.append({"month": month, "provider": preset(pid)["name"] if pid in PRESET_IDS else pid,
                            "model": model, **e})
    return out


def _deprecated(value) -> bool:
    if not value:
        return False
    try:
        return date.fromisoformat(str(value)[:10]) <= date.today()
    except ValueError:
        return False


def list_models(p: dict, transport: httpx.BaseTransport | None = None) -> list[dict]:
    """Modelle des Anbieters (GET /models, OpenAI-kompatibel) für die Auswahlliste.

    Je Modell: id und vision (True/False laut Anbieter, None wenn unbekannt). Modelle mit
    Bildverständnis zuerst; Mistral meldet das in capabilities.vision."""
    url = (p.get("base_url") or "").rstrip("/") + "/models"
    if not url.startswith(("https://", "http://")):
        raise AiError("Keine Adresse")
    headers = {"Authorization": f"Bearer {p['api_key']}"} if p.get("api_key") else {}
    try:
        with httpx.Client(timeout=httpx.Timeout(20.0, connect=10.0), transport=transport) as http:
            r = _fetch(http, "GET", url, headers=headers)
    except httpx.HTTPError as exc:
        raise AiError(f"Nicht erreichbar ({type(exc).__name__})") from exc
    if r.status_code in (401, 403):
        raise AiError(f"Zugriff verweigert ({r.status_code}): API-Schlüssel prüfen")
    if r.status_code != 200:
        raise AiError(f"Fehler {r.status_code}")
    try:
        data = r.json()
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise TypeError
    except (ValueError, TypeError) as exc:
        raise AiError("Unerwartete Antwort") from exc
    out: dict[str, dict] = {}
    for m in items:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str):
            continue
        mid = m["id"].strip()
        if not mid or len(mid) > 100 or any(ch.isspace() for ch in mid):
            continue
        caps = m.get("capabilities") if isinstance(m.get("capabilities"), dict) else {}
        vision = caps.get("vision") if isinstance(caps.get("vision"), bool) else None
        if is_ocr_model(mid):
            vision = True  # eigener OCR-Endpunkt, wird gesondert angesprochen
        elif caps.get("completion_chat") is False:
            continue  # kein Chat-Modell
        if _deprecated(m.get("deprecation")):
            continue  # bereits abgeschaltet
        out[mid] = {"id": mid, "vision": vision, "name": _str(m.get("name"), 100) or mid}
    return sorted(out.values(), key=lambda m: (m["vision"] is not True, m["id"].lower()))


def _prompt(doc_types: list[str] | None) -> str:
    return PROMPT.format(types=", ".join(doc_types or DOC_TYPES))


def recognize(images: list[bytes], settings: dict, transport: httpx.BaseTransport | None = None,
              doc_types: list[str] | None = None, allowed: Callable[[], bool] = lambda: True) -> dict | None:
    """Bilder (JPEG/PNG …, höchstens MAX_PAGES) erkennen lassen.

    Probiert alle eingeschalteten Anbieter der Reihe nach, je Anbieter alle Modelle.
    Liefert die geprüften Werte plus „provider“ und „model“, oder None. ``allowed`` wird vor jeder Anfrage
    gefragt, ob die Bilder noch gesendet werden dürfen.
    """
    cfg = normalize(settings)
    prepared = [b for b in (prepare_image(i) for i in images[:MAX_PAGES]) if b]
    if not prepared:
        return None
    prompt = _prompt(doc_types)
    with httpx.Client(timeout=TIMEOUT, transport=transport) as http:
        for p in cfg["providers"]:
            if not usable(p):
                continue
            for model in p["models"]:
                if _cooling(p["id"], model):
                    continue
                if not allowed():
                    return None
                try:
                    raw = _json_object(_ask(http, p, model, prepared, prompt))
                except AiError as exc:
                    log.warning("KI-Erkennung: %s / %s: %s", p["id"], model, exc)
                    _note(p["id"], model, str(exc))
                    continue
                if raw is None:
                    log.warning("KI-Erkennung: %s / %s: Antwort ist kein JSON", p["id"], model)
                    _note(p["id"], model, "Antwort ist kein JSON")
                    continue
                _note(p["id"], model, None)
                result = validate(raw, doc_types)
                result.update(provider=preset(p["id"])["name"], model=model)
                return result
    return None


def test_image() -> bytes:
    """Kleines Testbild mit gut lesbarem Text."""
    from PIL import ImageDraw, ImageFont

    img = Image.new("RGB", (640, 240), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=40)
    except TypeError:  # ältere Pillow
        font = ImageFont.load_default()
    draw.text((30, 40), "TESTBON", fill="black", font=font)
    draw.text((30, 130), "SUMME 12,34 EUR", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def test(settings: dict, transport: httpx.BaseTransport | None = None) -> list[dict]:
    """Jedes Modell jedes eingeschalteten Anbieters einzeln mit dem Testbild prüfen."""
    cfg = normalize(settings)
    img = prepare_image(test_image())
    prompt = _prompt(None)
    out = []
    with httpx.Client(timeout=httpx.Timeout(45.0, connect=10.0), transport=transport) as http:
        for p in cfg["providers"]:
            if not p.get("enabled"):
                continue
            name = preset(p["id"])["name"]
            if not usable(p):
                out.append({"provider": name, "model": "", "ok": False,
                            "error": "API-Schlüssel fehlt" if p.get("base_url") and p.get("models")
                            else "Adresse oder Modell fehlt", "ms": 0})
                continue
            for model in p["models"]:
                t0 = time.monotonic()
                try:
                    raw = _json_object(_ask(http, p, model, [img], prompt))
                    if raw is None:
                        raise AiError("Antwort ist kein JSON")
                    res = validate(raw)
                    entry = {"ok": True, "error": None, "amount": res["amount"],
                             "read_ok": res["amount"] == "12.34"}
                except AiError as exc:
                    entry = {"ok": False, "error": str(exc)}
                out.append({"provider": name, "model": model, "ms": int((time.monotonic() - t0) * 1000), **entry})
    return out


def stamp(result: dict, fields: list[str]) -> dict:
    """Eintrag für meta["ai"]: wer erkannt hat und welche Felder übernommen wurden, ohne Inhalte."""
    return {"provider": result["provider"], "model": result["model"], "fields": fields,
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
