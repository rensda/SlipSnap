"""SQL-Injection: typische Angriffswerte in allen Eingaben dürfen nur als Daten ankommen."""
from urllib.parse import quote

import pytest

PAYLOADS = [
    "' OR '1'='1",
    "1' OR 1=1 --",
    "x'; DROP TABLE documents; --",
    "\" OR \"\"=\"",
    "1; DELETE FROM users",
    "' UNION SELECT username, display_name FROM users --",
    "%' OR 1=1 --",
    "*",
    "\x00",
]


def _counts(app):
    with app.state.ctx.db.connect() as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("users", "documents", "categories", "credentials")}


@pytest.mark.parametrize("payload", PAYLOADS)
def test_injection_payloads_are_plain_data(app, family, payload):
    admin, anna = family
    secret = anna.upload("private").json()  # darf der Admin nie sehen
    mine = admin.upload("shared").json()
    before = _counts(app)
    c = admin.client

    # Suche und Filter
    for key in ("q", "category", "tag", "doc_type"):
        r = c.get("/api/docs", params={key: payload})
        assert r.status_code == 200, (key, r.text)
        assert secret["id"] not in [d["id"] for d in r.json()["documents"]]
    assert c.get("/api/docs", params={"owner": payload}).status_code == 422
    assert c.get("/api/docs/overview", params={"owner": payload}).status_code == 422

    # Dokument-IDs und Seitennummern
    assert c.get(f"/api/docs/{quote(payload, safe='')}").status_code in (404, 405)
    assert c.get(f"/api/docs/{mine['id']}" + quote("' OR '1'='1")).status_code == 404
    assert c.get(f"/api/docs/{mine['id']}/pages/{quote(payload, safe='')}").status_code in (404, 422)

    # Freitext wird unverändert gespeichert und zurückgegeben
    r = c.patch(f"/api/docs/{mine['id']}", json={"title": payload, "notes": payload, "tags": [payload]})
    assert r.status_code == 200, r.text
    clean = payload.strip()
    assert r.json()["meta"].get("title", "") == clean
    r = c.post("/api/categories", json={"name": "K " + payload, "color": "#123456"})
    assert r.status_code in (200, 422), r.text
    r = c.post("/api/users", json={"username": payload, "display_name": "x"})
    assert r.status_code == 422  # Benutzername nur [A-Za-z0-9._-]
    r = c.post("/api/users", json={"username": "evil", "display_name": payload})
    assert r.status_code == 200, r.text

    after = _counts(app)
    assert after["documents"] == before["documents"]
    assert after["credentials"] == before["credentials"]
    assert after["users"] == before["users"] + 1
    assert after["categories"] in (before["categories"], before["categories"] + 1)
    # Annas privater Beleg bleibt für den Admin unsichtbar
    assert c.get(f"/api/docs/{secret['id']}").status_code in (403, 404)
