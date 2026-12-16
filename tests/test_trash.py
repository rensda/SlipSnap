"""Papierkorb: 30 Tage wiederherstellbar, danach endgültig gelöscht."""
from datetime import datetime, timedelta, timezone

from app import trash


def _ids(person, path="/api/docs"):
    r = person.client.get(path)
    assert r.status_code == 200, r.text
    return {d["id"] for d in r.json()["docs" if "trash" in path else "documents"]}


def test_trash_restore_and_purge(app, family):
    admin, anna = family
    a_priv = anna.upload("private", title="Annas Geheimnis").json()
    a_shared = anna.upload("shared", title="Familie").json()
    mine = admin.upload("private", title="Meins").json()

    # Löschen verschiebt in den Papierkorb
    assert anna.client.delete(f"/api/docs/{a_priv['id']}").json()["trash"] is True
    assert admin.client.delete(f"/api/docs/{a_shared['id']}").status_code == 200
    assert admin.client.delete(f"/api/docs/{mine['id']}").status_code == 200
    assert a_priv["id"] not in _ids(anna) and a_shared["id"] not in _ids(anna)
    assert anna.client.get(f"/api/docs/{a_priv['id']}").status_code == 404

    # Papierkorb: eigene + (Admin) alle „für alle“, nie private anderer
    assert _ids(anna, "/api/docs/trash") == {a_priv["id"], a_shared["id"]}
    assert _ids(admin, "/api/docs/trash") == {a_shared["id"], mine["id"]}
    t = anna.client.get("/api/docs/trash").json()
    entry = next(d for d in t["docs"] if d["id"] == a_shared["id"])
    assert t["keep_days"] == 30 and entry["deleted_by"] == "Rene" and entry["meta"]["title"] == "Familie"
    assert admin.client.post(f"/api/docs/{a_priv['id']}/restore").status_code == 404

    # Wiederherstellen
    assert anna.client.post(f"/api/docs/{a_priv['id']}/restore").status_code == 200
    assert a_priv["id"] in _ids(anna)
    assert anna.client.get(f"/api/docs/{a_priv['id']}").json()["meta"]["title"] == "Annas Geheimnis"
    assert anna.client.post(f"/api/docs/{a_priv['id']}/restore").status_code == 404  # nicht mehr im Papierkorb
    assert anna.client.delete(f"/api/docs/{a_priv['id']}/purge").status_code == 404  # nur aus dem Papierkorb

    # Endgültig löschen
    assert admin.client.delete(f"/api/docs/{mine['id']}/purge").status_code == 200
    assert mine["id"] not in _ids(admin, "/api/docs/trash")
    assert not (app.state.ctx.files._dir(mine["id"])).exists()

    # Automatisch nach 30 Tagen
    ctx = app.state.ctx
    assert trash.purge(ctx) == 0
    assert trash.purge(ctx, now=datetime.now(timezone.utc) + timedelta(days=31)) == 1
    assert _ids(admin, "/api/docs/trash") == set()
    assert _ids(anna, "/api/docs/trash") == set()
