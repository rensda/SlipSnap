"""Duplikat-Erkennung: nur gleiche Datei (SHA-256)."""
from conftest import jpeg_bytes


def _up(person, color, visibility="shared"):
    r = person.client.post("/api/docs", data={"visibility": visibility},
                           files=[("files", ("bon.jpg", jpeg_bytes(color), "image/jpeg"))])
    assert r.status_code == 200, r.text
    return r.json()


def _dups(person):
    return {d["id"]: d["duplicates"] for d in person.client.get("/api/docs").json()["documents"]}


def test_same_file_is_never_stored_twice(family):
    admin, anna = family
    a = _up(admin, (10, 20, 30))
    assert a["duplicates"] == []
    r = admin.client.post("/api/docs", data={"visibility": "private"},
                          files=[("files", ("kopie.jpg", jpeg_bytes((10, 20, 30)), "image/jpeg"))])
    assert r.status_code == 409 and r.json()["detail"]["id"] == a["id"]
    assert r.json()["detail"]["message"].startswith("Diese Datei ist schon gespeichert")
    assert len(admin.client.get("/api/docs").json()["documents"]) == 1
    # Anna sieht das geteilte Dokument: auch sie legt die Datei nicht nochmals an
    assert anna.client.post("/api/docs", data={"visibility": "private"},
                            files=[("files", ("a.jpg", jpeg_bytes((10, 20, 30)), "image/jpeg"))]).status_code == 409
    # Privates des Admins bleibt geheim: Anna darf dieselbe Datei anlegen, ohne davon zu erfahren
    priv = _up(admin, (40, 50, 60), "private")
    p = _up(anna, (40, 50, 60), "shared")
    assert p["duplicates"] == [] and priv["id"] != p["id"]
    # Im Papierkorb zählt nicht
    assert admin.client.delete(f"/api/docs/{a['id']}").status_code == 200
    assert _up(admin, (10, 20, 30))["id"] != a["id"]


def test_same_file_sent_twice_at_once_is_stored_once(app, admin, monkeypatch):
    """„Nochmal“ nach einer abgebrochenen Verbindung, während der erste Versuch am Server noch läuft."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from fastapi import HTTPException

    from app import routes_docs
    ctx = app.state.ctx
    session = ctx.sessions.get(admin.client.cookies.get("slipsnap_sid"))
    user = routes_docs.CurrentUser(session.user_id, "rene", "Rene", True, session.user_key, session)
    both = threading.Barrier(2)
    slow = routes_docs.prepare_pages

    def wait_for_other(*args, **kwargs):
        both.wait(20)  # beide haben die Prüfung am Anfang hinter sich
        return slow(*args, **kwargs)

    monkeypatch.setattr(routes_docs, "prepare_pages", wait_for_other)
    raw = [(jpeg_bytes((70, 80, 90)), "image/jpeg", "bon.jpg")]

    def send(_):
        try:
            return routes_docs._create_doc(ctx, user, raw, "shared", {})["id"]
        except HTTPException as exc:
            assert exc.status_code == 409
            return exc.detail["id"]

    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(send, range(2)))
    assert ids[0] == ids[1]
    assert len(admin.client.get("/api/docs").json()["documents"]) == 1


def test_legacy_same_file_is_marked():
    from app.routes_docs import _dup_map
    docs = [{"id": "a", "meta": {"hashes": ["x"]}}, {"id": "b", "meta": {"hashes": ["x"]}},
            {"id": "c", "meta": {"hashes": ["y"], "title": "BILLA", "doc_date": "2026-12-01", "amount": "1.00"}},
            {"id": "d", "meta": {"hashes": ["z"], "title": "BILLA", "doc_date": "2026-12-01", "amount": "1.00"}}]
    same: set = set()
    assert _dup_map(docs, same) == {"a": ["b"], "b": ["a"]}
    assert same == {"a", "b"}


def test_same_merchant_date_amount_is_no_duplicate(admin):
    """Rene: zwei ASFINAG-Belege, gleicher Tag und Betrag, sind verschiedene Fahrten – kein Duplikat."""
    a = _up(admin, (200, 0, 0))
    b = _up(admin, (0, 200, 0))
    for d in (a, b):
        assert admin.client.patch(f"/api/docs/{d['id']}", json={
            "title": "ASFINAG", "doc_date": "2026-12-08", "amount": "7,50"}).status_code == 200
    assert _dups(admin) == {a["id"]: [], b["id"]: []}
