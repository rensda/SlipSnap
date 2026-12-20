"""Admin-Protokoll: wer hat wann was erfasst/geändert/gelöscht – ohne Inhalte privater Dokumente."""
import json

from app import trash


def test_audit_log(app, family):
    admin, anna = family
    secret = anna.upload("private", title="Arztrechnung Geheim").json()
    shared = anna.upload("shared", title="Familieneinkauf").json()
    anna.client.patch(f"/api/docs/{secret['id']}", json={"amount": "99,00", "title": "Noch geheimer"})
    anna.client.patch(f"/api/docs/{shared['id']}", json={"amount": "12,50"})
    anna.client.patch(f"/api/docs/{shared['id']}", json={"amount": "12,50"})  # keine Änderung: kein Eintrag
    anna.client.delete(f"/api/docs/{secret['id']}")
    admin.client.delete(f"/api/docs/{shared['id']}")
    admin.client.post(f"/api/docs/{shared['id']}/restore")

    assert anna.client.get("/api/audit").status_code == 403
    r = admin.client.get("/api/audit")
    assert r.status_code == 200
    entries = r.json()["entries"]
    got = [(e["user"], e["action"], e["visibility"]) for e in reversed(entries)]
    assert got == [
        ("Anna", "create", "private"), ("Anna", "create", "shared"),
        ("Anna", "update", "private"), ("Anna", "update", "shared"),
        ("Anna", "delete", "private"), ("Rene", "delete", "shared"), ("Rene", "restore", "shared"),
    ]
    upd_shared = next(e for e in entries if e["action"] == "update" and e["visibility"] == "shared")
    assert upd_shared["detail"] == {"fields": ["Betrag"]}
    assert upd_shared["doc"] == {"id": shared["id"], "title": "Familieneinkauf", "deleted": False}
    for e in entries:
        if e["visibility"] == "private":
            assert "doc" not in e and "fields" not in e["detail"]
    # Keine Inhalte privater Dokumente – weder in der Antwort noch in der Datenbank
    assert "Geheim" not in r.text and "99" not in json.dumps([e["detail"] for e in entries])
    with app.state.ctx.db.connect() as conn:
        dump = json.dumps([dict(x) for x in conn.execute("SELECT * FROM audit_log")])
    assert "Geheim" not in dump and "Familieneinkauf" not in dump and "12,50" not in dump

    # Seiten
    page = admin.client.get("/api/audit", params={"limit": 3}).json()
    assert len(page["entries"]) == 3 and page["more"] is True
    rest = admin.client.get("/api/audit", params={"before": page["entries"][-1]["id"]}).json()
    assert len(rest["entries"]) == 4 and rest["more"] is False


def test_audit_system_purge(app, family):
    from datetime import datetime, timedelta, timezone
    admin, _ = family
    d = admin.upload("shared").json()
    admin.client.delete(f"/api/docs/{d['id']}")
    trash.purge(app.state.ctx, now=datetime.now(timezone.utc) + timedelta(days=31))
    e = admin.client.get("/api/audit").json()["entries"][0]
    assert e["action"] == "purge" and e["system"] is True and e["detail"] == {"auto": True}


def test_audit_owner_not_shown_as_new_user_after_delete(app, family):
    """Ein nach dem Löschen angelegter Benutzer bekommt nicht die ID des gelöschten –
    alte Protokolleinträge erscheinen nicht unter seinem Namen."""
    admin, anna = family
    anna.upload("private")
    anna_id = next(u["id"] for u in admin.client.get("/api/users").json()["users"] if u["username"] == "anna")
    assert admin.client.delete(f"/api/users/{anna_id}").status_code == 200
    r = admin.client.post("/api/users", json={"username": "ben", "display_name": "Ben"})
    assert r.status_code == 200, r.text
    ben_id = next(u["id"] for u in admin.client.get("/api/users").json()["users"] if u["username"] == "ben")
    assert ben_id != anna_id
    entries = admin.client.get("/api/audit").json()["entries"]
    create = next(e for e in entries if e["action"] == "create")
    assert create["user"] == "Anna" and create["owner"] != "Ben"
    assert all(e["owner"] != "Ben" for e in entries)
