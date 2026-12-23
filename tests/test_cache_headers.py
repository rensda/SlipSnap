"""Nach einem Update dürfen Handys keine alte App-Version aus dem Browser-Cache nutzen,
und private Seiten dürfen dort nach dem Abmelden nicht mehr liegen."""
import io
import re

import pytest
from PIL import Image

from conftest import jpeg_bytes


def test_static_revalidated_and_versioned(app):
    from fastapi.testclient import TestClient
    c = TestClient(app, base_url="https://testserver")
    html = c.get("/").text
    m = re.search(r'/static/app\.js\?v=([0-9a-f]{12})"', html)
    assert m and all(f'/static/{name}?v={m.group(1)}"' in html for name in ("styles.css", "widgets.css", "en.js", "widgets.js", "start.js"))
    r = c.get(f"/static/app.js?v={m.group(1)}")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert c.get("/static/styles.css").headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("visibility,expected", [("private", "no-store"), ("shared", "private, max-age=3600")])
def test_private_pages_are_not_cached(app, admin, monkeypatch, visibility, expected):
    monkeypatch.setattr(app.state.ctx.ocr, "enqueue", lambda *a, **k: None)
    pdf = io.BytesIO()
    Image.new("RGB", (300, 400), "white").save(pdf, "PDF")
    r = admin.client.post("/api/docs", data={"visibility": visibility},
                          files=[("files", ("a.jpg", jpeg_bytes(), "image/jpeg")),
                                 ("files", ("b.pdf", pdf.getvalue(), "application/pdf"))])
    assert r.status_code == 200, r.text
    base = f"/api/docs/{r.json()['id']}/pages"
    for url in (f"{base}/1", f"{base}/1?thumb=true", f"{base}/2/render?p=1"):
        r = admin.client.get(url)
        assert r.status_code == 200, (url, r.text)
        assert r.headers["cache-control"] == expected, url


def test_logout_clears_browser_cache(admin):
    r = admin.client.post("/api/logout")
    assert r.status_code == 200 and r.headers["clear-site-data"] == '"cache"'


def test_switch_to_private_clears_browser_cache(app, admin, monkeypatch):
    """Als „für alle“ geöffnete Seiten lägen sonst noch bis zu einer Stunde im Browser."""
    monkeypatch.setattr(app.state.ctx.ocr, "enqueue", lambda *a, **k: None)
    url = f"/api/docs/{admin.upload('shared').json()['id']}"
    assert "clear-site-data" not in admin.client.patch(url, json={"title": "Beleg"}).headers
    assert admin.client.patch(url, json={"visibility": "private"}).headers["clear-site-data"] == '"cache"'
