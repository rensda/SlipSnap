"""Eine langsame Anfrage darf nicht den ganzen Server anhalten (alle Anfragen teilen sich eine Ereignisschleife)."""
import asyncio
import threading
import time

import httpx

from app import routes_backup
from conftest import ORIGIN, jpeg_bytes


def _longest_stall(app, person, path: str, **kwargs) -> tuple[httpx.Response, float]:
    """Antwort und längste Zeit in Sekunden, in der die Ereignisschleife währenddessen stand"""
    async def run():
        worst, done = 0.0, False

        async def ticker():
            nonlocal worst
            while not done:
                start = time.perf_counter()
                await asyncio.sleep(0.01)
                worst = max(worst, time.perf_counter() - start)
        tick = asyncio.create_task(ticker())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, timeout=60,
                                     headers={"Origin": ORIGIN}, cookies=dict(person.client.cookies)) as client:
            r = await client.post(path, **kwargs)
        done = True
        await tick
        return r, worst
    return asyncio.run(run())


def test_crop_waits_for_the_database_without_stopping_the_server(app, admin, monkeypatch):
    c = app.state.ctx
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("bon.jpg", jpeg_bytes(unique=True), "image/jpeg"))])
    c.ocr.wait(120)
    monkeypatch.setattr(c.ocr, "crop", lambda *a: True)
    monkeypatch.setattr(c.ocr, "uncrop", lambda *a: True)
    for action in ("crop", "uncrop"):
        locked = threading.Event()

        def other_writer():
            with c.db.transaction():
                locked.set()
                time.sleep(2)
        t = threading.Thread(target=other_writer)
        t.start()
        assert locked.wait(10)
        answer, stall = _longest_stall(app, admin, f"/api/docs/{r.json()['id']}/pages/1/{action}")
        t.join(10)
        assert answer.status_code == 200, answer.text
        assert stall < 1, action


def test_restore_does_not_stop_the_server(app, admin, monkeypatch):
    """Entpacken und Einspielen dauern bei großen Backups Minuten."""
    def slow(*args):
        time.sleep(2)
        return {"ok": True}
    monkeypatch.setattr(routes_backup, "_restore_from", slow)
    answer, stall = _longest_stall(app, admin, "/api/backup/restore", data={"passphrase": "egal"},
                                   files={"file": ("b.slipsnap", b"x", "application/octet-stream")})
    assert answer.json() == {"ok": True}
    assert stall < 1
