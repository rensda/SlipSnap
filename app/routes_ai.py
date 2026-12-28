"""Einstellungen für die KI-Erkennung (nur Administratoren). Schlüssel werden nie zurückgegeben."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import ai_vision
from .context import AppContext
from .deps import CurrentUser, admin_user, ctx, saving_as_admin

router = APIRouter(prefix="/api/ai-settings")


def _stored(c: AppContext) -> dict:
    return ai_vision.normalize(c.settings_store.get(ai_vision.SETTINGS_KEY))


@router.get("")
def get_settings(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    return ai_vision.public_config(_stored(c)) | {"usage": ai_vision.usage_summary(c.settings_store)}


class ProviderSettings(BaseModel):
    id: str = Field(max_length=20)
    enabled: bool = False
    base_url: str = Field(default="", max_length=300)
    models: list[str] = Field(default_factory=list, max_length=10)
    api_key: str | None = Field(default=None, max_length=500)  # leer = unverändert
    clear_key: bool = False


class AiSettings(BaseModel):
    enabled: bool = False
    include_private: bool = False
    providers: list[ProviderSettings] = Field(default_factory=list, max_length=10)


@router.put("")
def save_settings(body: AiSettings, c: AppContext = Depends(ctx), me: CurrentUser = Depends(admin_user)):
    current = {p["id"]: p for p in _stored(c)["providers"]}
    seen, providers = set(), []
    for p in body.providers:
        if p.id not in current or p.id in seen:
            raise HTTPException(422, "Unbekannter Anbieter")
        seen.add(p.id)
        url = p.base_url.strip().rstrip("/")
        if url and not (url.startswith("https://") or (p.id == "custom" and url.startswith("http://"))):
            raise HTTPException(400, "Die Adresse muss mit https:// beginnen")
        models = [m.strip() for m in p.models if m.strip()]
        if any(len(m) > 100 or any(ch.isspace() for ch in m) for m in models):
            raise HTTPException(400, "Ungültige Modell-ID")
        key = "" if p.clear_key else (p.api_key.strip() if p.api_key else current[p.id].get("api_key", ""))
        providers.append({"id": p.id, "enabled": p.enabled, "base_url": url, "models": models, "api_key": key})
    providers += [current[pid] for pid in current if pid not in seen]
    cfg = {"enabled": body.enabled, "include_private": body.include_private, "providers": providers}
    if cfg["enabled"] and not any(ai_vision.usable(p) for p in ai_vision.normalize(cfg)["providers"]):
        raise HTTPException(400, "Mindestens ein Anbieter mit Adresse, Modell und ggf. Schlüssel muss eingeschaltet sein")
    with saving_as_admin(c, me.session):
        c.settings_store.set(ai_vision.SETTINGS_KEY, cfg)
    return ai_vision.public_config(cfg)


@router.post("/test")
def test(c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    """Gespeicherte Anbieter mit einem kleinen Testbild („TESTBON 12,34 EUR“) prüfen."""
    results = ai_vision.test(_stored(c), transport=c.ocr.ai_transport)
    return {"results": results}


@router.get("/models/{provider_id}")
def models(provider_id: str, c: AppContext = Depends(ctx), _: CurrentUser = Depends(admin_user)):
    """Modelle eines Anbieters für die Auswahlliste (mit dem gespeicherten Schlüssel)."""
    p = next((p for p in _stored(c)["providers"] if p["id"] == provider_id), None)
    if p is None:
        raise HTTPException(404, "Unbekannter Anbieter")
    try:
        return {"models": ai_vision.list_models(p, transport=c.ocr.ai_transport)}
    except ai_vision.AiError as exc:
        raise HTTPException(502, str(exc)) from exc
