"""Nach einem Update dürfen Handys keine alte App-Version aus dem Browser-Cache nutzen."""
import re


def test_static_revalidated_and_versioned(app):
    from fastapi.testclient import TestClient
    c = TestClient(app, base_url="https://testserver")
    html = c.get("/").text
    m = re.search(r'/static/app\.js\?v=([0-9a-f]{12})"', html)
    assert m and f'/static/styles.css?v={m.group(1)}"' in html
    r = c.get(f"/static/app.js?v={m.group(1)}")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert c.get("/static/styles.css").headers["cache-control"] == "no-cache"
