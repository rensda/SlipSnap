from conftest import Person, new_client


def test_status_before_setup(app):
    r = new_client(app).get("/api/status").json()
    assert r["setup_required"] is True and r["user"] is None


def test_setup_creates_admin_and_logs_in(admin):
    st = admin.client.get("/api/status").json()
    assert st["setup_required"] is False
    assert st["user"]["is_admin"] is True
    assert admin.recovery_code


def test_setup_only_once(app, admin):
    r = new_client(app).post("/api/setup/begin", json={"username": "mallory", "display_name": "M"})
    assert r.status_code == 409


def test_logout_and_passkey_login(admin):
    admin.client.post("/api/logout")
    assert admin.client.get("/api/status").json()["user"] is None
    assert admin.login().json() == {"ok": True}
    assert admin.client.get("/api/status").json()["user"]["username"] == "rene"


def test_without_prf_requires_passphrase(app):
    p = Person(app, prf=False)
    r = p.setup()
    assert r.status_code == 400
    assert "Passphrase" in r.json()["detail"]
    p.auth.creds.clear()  # dieser Passkey wurde nicht gespeichert
    r = p.setup(passphrase="sehr-geheim-123")
    assert r.status_code == 200
    p.client.post("/api/logout")
    r = p.login().json()
    assert r["need_unlock"] is True and r["has_passphrase"] is True
    assert p.client.post("/api/unlock", json={"passphrase": "falsch-falsch"}).status_code == 401
    assert p.client.post("/api/unlock", json={"passphrase": "sehr-geheim-123"}).status_code == 200
    assert p.client.get("/api/status").json()["user"]["username"] == "rene"


def test_recovery_code_login(app, admin):
    other = new_client(app)
    r = other.post("/api/recover", json={"username": "rene", "recovery_code": "AAAA-BBBB"})
    assert r.status_code == 401
    r = other.post("/api/recover", json={"username": "rene", "recovery_code": admin.recovery_code.lower()})
    assert r.status_code == 200
    assert other.get("/api/status").json()["user"]["username"] == "rene"


def test_cross_origin_post_rejected(app, admin):
    r = admin.client.post("/api/logout", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_invite_flow_and_reuse(app, admin):
    r = admin.client.post("/api/users", json={"username": "max", "display_name": "Max"})
    url = r.json()["invite_url"]
    assert url.startswith("https://belege.example.test/#/einladung/")
    m = Person(app)
    assert m.accept_invite(url).status_code == 200
    assert m.client.get("/api/status").json()["user"]["is_admin"] is False
    token = url.rsplit("/", 1)[1]
    assert new_client(app).post("/api/invite/begin", json={"token": token}).status_code == 404


def test_non_admin_cannot_manage_users(family):
    _, anna = family
    assert anna.client.get("/api/users").status_code == 403


def test_disabled_user_is_logged_out(family):
    admin, anna = family
    users = admin.client.get("/api/users").json()["users"]
    anna_id = next(u["id"] for u in users if u["username"] == "anna")
    assert admin.client.patch(f"/api/users/{anna_id}", json={"disabled": True}).status_code == 200
    assert anna.client.get("/api/docs").status_code == 401
    assert anna.login().status_code == 401


def test_last_admin_protected(admin):
    me = admin.client.get("/api/status").json()["user"]["id"]
    assert admin.client.patch(f"/api/users/{me}", json={"is_admin": False}).status_code == 400
