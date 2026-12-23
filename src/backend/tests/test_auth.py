"""Tests for authentication (Phase 1)."""
from app.services.auth import get_password_hash, verify_password


def test_password_hash_and_verify():
    password = "secure-password-123"
    hashed = get_password_hash(password)
    assert hashed != password
    assert verify_password(password, hashed) is True
    assert verify_password("wrong-password", hashed) is False


def test_password_hash_different_each_time():
    """Bcrypt uses random salt, so hashes differ even for same password."""
    h1 = get_password_hash("same-password")
    h2 = get_password_hash("same-password")
    assert h1 != h2
    assert verify_password("same-password", h1) is True
    assert verify_password("same-password", h2) is True
