"""In-memory user store used for the demo login flow."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass
class User:
    id: str
    username: str
    password_hash: str


def _hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


class UserRepository:
    """Simple in-memory user store, seeded with one demo user."""

    def __init__(self) -> None:
        self._users: dict[str, User] = {}
        self._seed()

    def _seed(self) -> None:
        self.add_user("alice", "wonderland123")

    def add_user(self, username: str, password: str) -> User:
        user = User(
            id=f"user-{len(self._users) + 1}",
            username=username,
            password_hash=_hash_password(password),
        )
        self._users[username] = user
        return user

    def find_by_username(self, username: str) -> User | None:
        return self._users.get(username)

    def verify_password(self, username: str, password: str) -> bool:
        user = self._users.get(username)
        if user is None:
            return False
        return user.password_hash == _hash_password(password)
