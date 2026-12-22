"""Duplikat-Erkennung: nur gleiche Datei (SHA-256)."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import crypto, docmeta, routes_docs
from conftest import jpeg_bytes, new_client


def _send(person, *names, visibility="shared"):
    """Je Name eine Datei, deren Inhalt nur vom Namen abhängt."""
    return person.client.post("/api/docs", data={"visibility": visibility}, files=[
        ("files", (n, jpeg_bytes(tuple(n.encode()[:3])), "image/jpeg")) for n in names])


def _detail(person, doc_id):
    return person.client.get(f"/api/docs/{doc_id}").json()


def _count(person):
    return len(person.client.get("/api/docs").json()["documents"])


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
    from fastapi import HTTPException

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


def test_known_files_are_left_out_and_the_rest_is_stored(family):
    """Mehrere Fotos auf einmal gewählt, eines davon gibt es schon: Die übrigen dürfen nicht verloren gehen."""
    admin, _ = family
    first = _send(admin, "aaa.jpg").json()
    assert "left_out" not in first
    r = _send(admin, "aaa.jpg", "bbb.jpg", "ccc.jpg")
    assert r.status_code == 200, r.text
    assert r.json()["left_out"] == "Gesichert ohne „aaa.jpg“: Die Datei ist schon gespeichert"
    m = _detail(admin, r.json()["id"])["meta"]
    assert m["original_names"] == ["bbb.jpg", "ccc.jpg"] and len(r.json()["pages"]) == 2
    assert m["notes"] == "Nicht übernommen: aaa.jpg (schon gespeichert)"
    # Antwort verloren und nochmals gesendet: nichts Neues, gezeigt wird der Beleg aus dem ersten Versuch
    again = _send(admin, "aaa.jpg", "bbb.jpg", "ccc.jpg")
    assert again.status_code == 409 and again.json()["detail"]["id"] == r.json()["id"]
    r = _send(admin, "bbb.jpg", "ddd.jpg", "aaa.jpg")
    assert r.json()["left_out"] == "Gesichert ohne 2 Dateien: Sie sind schon gespeichert"
    assert r.json()["meta"]["notes"] == "Nicht übernommen: bbb.jpg (schon gespeichert), aaa.jpg (schon gespeichert)"
    assert _count(admin) == 3


def test_left_out_private_files_are_not_revealed(family):
    admin, anna = family
    assert _send(anna, "geheim.jpg", visibility="private").status_code == 200
    # Annas Beleg „für alle“ verrät nicht, dass es die Datei „Nur für mich“ gibt; Anna selbst erfährt es
    r = _send(anna, "geheim.jpg", "neu.jpg")
    assert r.json()["left_out"].startswith("Gesichert ohne „geheim.jpg“")
    assert _detail(admin, r.json()["id"])["meta"]["notes"] == ""
    assert "geheim" not in json.dumps([admin.client.get(u).json() for u in ("/api/docs", "/api/audit")]
                                      + [_detail(admin, r.json()["id"])])
    r = _send(anna, "geheim.jpg", "noch.jpg", visibility="private")
    assert r.json()["left_out"].startswith("Gesichert ohne „geheim.jpg“")
    assert r.json()["meta"]["notes"] == ""  # auch dieser Beleg kann später „für alle“ werden
    # Der Admin darf Annas Datei anlegen, ohne davon zu erfahren
    r = _send(admin, "geheim.jpg", "xyz.jpg")
    assert "left_out" not in r.json() and len(r.json()["pages"]) == 2


@pytest.mark.parametrize("pair", ["app+app", "app+inbox", "inbox+inbox"])
@pytest.mark.parametrize("files", [("aaa.jpg",), ("bbb.jpg", "aaa.jpg")])
def test_same_file_from_two_sources_at_once(app, admin, monkeypatch, pair, files):
    """Zweimal kurz hintereinander geteilt bzw. gesichert: Beide haben die erste Prüfung schon hinter sich."""
    token = admin.client.post("/api/upload-token").json()["token"]
    phone = new_client(app)
    both, slow = threading.Barrier(2), routes_docs.prepare_pages

    def wait_for_other(*args, **kwargs):
        both.wait(20)
        return slow(*args, **kwargs)

    monkeypatch.setattr(routes_docs, "prepare_pages", wait_for_other)

    def send(way, names):
        if way == "app":
            return _send(admin, *names)
        return phone.post("/api/inbox", headers={"Authorization": f"Bearer {token}"},
                          files=[("files", (n, jpeg_bytes(tuple(n.encode()[:3])), "image/jpeg")) for n in names])

    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(send, pair.split("+"), (("aaa.jpg",), files)))
    docs = [_detail(admin, d["id"])["meta"] for d in admin.client.get("/api/docs").json()["documents"]]
    names = sorted(n for m in docs for n in m["original_names"])
    assert names == sorted(files)  # jede Datei genau einmal
    if len(files) == 1:
        assert sorted(r.status_code for r in got) == [200, 409]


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


def test_broken_title_of_a_duplicate_does_not_block_the_document(app, family):
    """Titel aus einer älteren Version mit einzelnem Surrogat: Belege mit derselben Datei lassen sich trotzdem öffnen."""
    admin, anna = family
    own = _up(anna, (90, 91, 92), "private")["id"]
    other = _up(admin, (90, 91, 92))["id"]
    c = app.state.ctx
    with c.db.transaction() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (other,)).fetchone()
        dek = crypto.decrypt(c.family_key, row["wrapped_key"], f"doc/{other}/key")
        meta = docmeta.load(row["meta"], dek, other) | {"title": "Titel \ud800"}
        conn.execute("UPDATE documents SET meta=? WHERE id=?",
                     (crypto.encrypt(dek, json.dumps(meta).encode(), f"doc/{other}/meta"), other))
    r = anna.client.get(f"/api/docs/{own}")
    assert r.status_code == 200 and [d["title"] for d in r.json()["duplicates"]] == ["Titel ?"]
