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
