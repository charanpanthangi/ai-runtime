"""Unit tests for UserRepository. These are unaffected by the token bug."""

from __future__ import annotations

from src.user.user_repository import UserRepository


def test_verify_password_succeeds_for_correct_credentials() -> None:
    repo = UserRepository()
    assert repo.verify_password("alice", "wonderland123") is True


def test_verify_password_fails_for_incorrect_credentials() -> None:
    repo = UserRepository()
    assert repo.verify_password("alice", "wrong-password") is False


def test_find_by_username_returns_none_for_unknown_user() -> None:
    repo = UserRepository()
    assert repo.find_by_username("nobody") is None
