from app import crypto
from app.db import Database, is_plain_sqlite


def test_database_is_encrypted_and_migrated(tmp_path):
    key = crypto.random_key()
    db = Database(tmp_path / "x.db", key, tmp_path / "b")
    assert db.migrate()[:2] == [1, 2]
    assert db.migrate() == []
    assert not is_plain_sqlite(tmp_path / "x.db")
    with db.connect() as conn:
        conn.execute("SELECT * FROM users").fetchall()


def test_wrong_key_cannot_open(tmp_path):
    Database(tmp_path / "x.db", crypto.random_key(), tmp_path / "b").migrate()
    other = Database(tmp_path / "x.db", crypto.random_key(), tmp_path / "b")
    try:
        other.current_version()
    except Exception:
        return
    raise AssertionError("Datenbank ließ sich mit falschem Schlüssel öffnen")


def _user(conn, uid, name):
    conn.execute("INSERT INTO users(id, username, display_name, status, webauthn_handle) VALUES (?,?,?,?,?)",
                 (uid, name, name.title(), "active", name.encode()))


def test_user_ids_are_never_reused_after_migration(tmp_path, monkeypatch):
    """Migration 11: bestehende Daten bleiben, gelöschte IDs (auch aus dem Protokoll) werden nicht neu vergeben."""
    import app.db as dbmod
    all_migrations = dbmod._migrations()
    monkeypatch.setattr(dbmod, "_migrations", lambda: [m for m in all_migrations if m[0] <= 10])
    db = Database(tmp_path / "x.db", crypto.random_key(), tmp_path / "b")
    db.migrate()
    with db.transaction() as conn:
        _user(conn, 1, "rene")
        _user(conn, 2, "anna")
        conn.execute("INSERT INTO credentials(id, user_id, public_key, name) VALUES (x'01', 2, x'00', 'iPhone')")
        conn.execute("INSERT INTO key_wraps(user_id, kind, salt, wrapped) VALUES (2, 'recovery', x'00', x'00')")
        conn.execute("INSERT INTO documents(id, owner_id, visibility, wrapped_key, meta) VALUES ('d1', 2, 'private', x'00', x'00')")
        conn.execute("INSERT INTO document_pages(document_id, page_no, mime, size) VALUES ('d1', 1, 'image/jpeg', 1)")
        # Benutzer 5 wurde früher gelöscht, steht aber noch im Protokoll
        conn.execute("INSERT INTO audit_log(user_id, user_name, action, owner_id) VALUES (5, 'Max', 'create', 5)")

    monkeypatch.setattr(dbmod, "_migrations", lambda: all_migrations)
    assert 11 in db.migrate()
    with db.transaction() as conn:
        assert [r["username"] for r in conn.execute("SELECT username FROM users ORDER BY id")] == ["rene", "anna"]
        for table in ("credentials", "key_wraps", "documents", "document_pages"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 1, table
        new_id = conn.execute("INSERT INTO users(username, display_name, webauthn_handle) VALUES ('ben','Ben',x'02')").lastrowid
        assert new_id == 6
        # Fremdschlüssel greifen nach der Migration wieder
        conn.execute("DELETE FROM users WHERE id=2")
        assert conn.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


def test_fresh_install_does_not_reuse_deleted_max_id(tmp_path):
    db = Database(tmp_path / "x.db", crypto.random_key(), tmp_path / "b")
    db.migrate()
    with db.transaction() as conn:
        conn.execute("INSERT INTO users(username, display_name, webauthn_handle) VALUES ('a','A',x'01')")
        b = conn.execute("INSERT INTO users(username, display_name, webauthn_handle) VALUES ('b','B',x'02')").lastrowid
        conn.execute("DELETE FROM users WHERE id=?", (b,))
        c = conn.execute("INSERT INTO users(username, display_name, webauthn_handle) VALUES ('c','C',x'03')").lastrowid
    assert c == b + 1
