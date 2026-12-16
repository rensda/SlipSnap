import pytest

from app import crypto


def test_encrypt_roundtrip_and_aad_binding():
    key = crypto.random_key()
    blob = crypto.encrypt(key, b"hallo", "a")
    assert crypto.decrypt(key, blob, "a") == b"hallo"
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(key, blob, "b")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(crypto.random_key(), blob, "a")


def test_recovery_code_normalization():
    code = crypto.new_recovery_code()
    assert len(crypto.normalize_recovery_code(code)) == 32
    salt = b"s" * 16
    assert crypto.wrap_key_from_recovery(code, salt) == crypto.wrap_key_from_recovery(code.lower().replace("-", " "), salt)


def test_master_key_created_once(tmp_path):
    p = tmp_path / "k" / "master.key"
    k1 = crypto.load_or_create_master_key(p)
    assert crypto.load_or_create_master_key(p) == k1
    assert oct(p.stat().st_mode)[-3:] == "600"
