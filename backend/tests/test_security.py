"""Тесты паролей, CSRF и проверки разрешений."""

from __future__ import annotations

import pytest

from backend.core.errors import AppError
from backend.core.models import SessionModel, User
from backend.core.security import (
    AuthContext,
    LoginThrottle,
    csrf_token_for,
    hash_password,
    normalize_username,
    token_hash,
    validate_password,
    validate_username,
    verify_password,
)


def test_username_normalization_and_validation() -> None:
    assert normalize_username("  Admin ") == "admin"
    assert validate_username("Admin.User-1") == "admin.user-1"

    with pytest.raises(AppError):
        validate_username("ab")
    with pytest.raises(AppError):
        validate_username("имя")
    with pytest.raises(AppError):
        validate_username("bad user")


def test_password_policy() -> None:
    validate_password("CorrectHorseBatteryStaple!", "admin")

    with pytest.raises(AppError):
        validate_password("short", "admin")
    with pytest.raises(AppError):
        validate_password("admin", "admin")
    with pytest.raises(AppError):
        validate_password(" has-trailing-space", "admin")


def test_password_hash_roundtrip() -> None:
    password_hash = hash_password("CorrectHorseBatteryStaple!")
    assert password_hash != "CorrectHorseBatteryStaple!"
    assert verify_password("CorrectHorseBatteryStaple!", password_hash) is True
    assert verify_password("wrong-password", password_hash) is False
    assert verify_password("whatever", "not-a-hash") is False


def test_csrf_token_is_deterministic_and_bound_to_session() -> None:
    first = csrf_token_for("session-token")
    assert first == csrf_token_for("session-token")
    assert first != csrf_token_for("other-token")
    assert len(first) == 64


def test_token_hash_is_sha256_hex() -> None:
    digest = token_hash("session-token")
    assert len(digest) == 64
    assert digest == token_hash("session-token")
    assert digest != token_hash("other-token")


def _auth(*permissions: str) -> AuthContext:
    user = User(
        id="user-1",
        username="admin",
        display_name="Admin",
        password_hash="x",
        role="operator",
        is_active=True,
    )
    return AuthContext(
        user=user,
        session_row=SessionModel(id="session-1", user_id=user.id),
        permissions=frozenset(permissions),
    )


def test_auth_context_permission_matching() -> None:
    assert _auth("chat.read").has_permission("chat.read") is True
    assert _auth("chat.read").has_permission("chat.write") is False
    assert _auth("chat.*").has_permission("chat.clear") is True
    assert _auth("chat.*").has_permission("hosts.read") is False
    assert _auth("*").has_permission("anything.at.all") is True


def test_auth_context_require() -> None:
    _auth("chat.read").require("chat.read")
    with pytest.raises(AppError):
        _auth("chat.read").require("chat.clear")


def test_login_throttle(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(
        "backend.core.security.time.monotonic", lambda: now[0]
    )

    throttle = LoginThrottle(max_attempts=2, window_seconds=60)
    assert throttle.check("ip:admin") == 0

    throttle.fail("ip:admin")
    assert throttle.check("ip:admin") == 0
    throttle.fail("ip:admin")

    wait = throttle.check("ip:admin")
    assert wait > 0

    # Другая пара IP+логин не заблокирована.
    assert throttle.check("ip:other") == 0

    now[0] += 61
    assert throttle.check("ip:admin") == 0

    throttle.success("ip:admin")
    assert throttle.check("ip:admin") == 0
