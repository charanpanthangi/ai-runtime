"""Minimal FastAPI app simulating the login endpoint for browser-based
("computer use") verification. Imports mock_repo's actual AuthService
directly, so it reflects mock_repo's current state live -- if the bug is
present, POST /login fails with 401; once fixed, it succeeds with 200.

Runs on its own, separate from the main project's own "src" package: this
process puts mock_repo/ (not the project root) at the front of sys.path, so
"from src.auth..." resolves against mock_repo/src, not ai-runtime-demo/src.

Run standalone: uv run python src/ui/mock_app.py
Or: uv run uvicorn src.ui.mock_app:app --port 8001  (run from mock_repo/, not project root)
"""

from __future__ import annotations

import sys
from pathlib import Path

_MOCK_REPO = Path(__file__).resolve().parent.parent.parent / "mock_repo"
if str(_MOCK_REPO) not in sys.path:
    sys.path.insert(0, str(_MOCK_REPO))

import importlib

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from src.auth import auth_service as _auth_service_module
from src.auth import token_validator as _token_validator_module
from src.user.user_repository import UserRepository

app = FastAPI(title="mock login app")

# mock_repo's UserRepository seeds "alice"/"wonderland123" by default; add
# the credentials the browser verification flow actually uses so a correct
# fix genuinely succeeds end to end, not just fails on a credentials
# mismatch that has nothing to do with the bug being tested.
_users = UserRepository()
_users.add_user("testuser", "testpass")

# This process is started once (by the UI or smoke_browser.py) and stays
# alive while the agent patches mock_repo/src/auth/auth_service.py on disk
# mid-session -- a plain module-level import would freeze AuthService's
# bytecode at startup and never see that edit. Reloading both modules fresh
# on every request (token_validator first, since auth_service imports from
# it) makes each login() call reflect mock_repo's current file contents.
# The exception types must come from the just-reloaded modules too: reload()
# creates NEW class objects, so a stale AuthenticationError imported once at
# startup would no longer match instances raised by the reloaded module.


class LoginRequest(BaseModel):
    username: str
    password: str


_LOGIN_FORM_HTML = """<!DOCTYPE html>
<html>
<head><title>Login</title></head>
<body>
  <h1>Login</h1>
  <form id="login-form">
    <input type="text" name="username" id="username" placeholder="Username" />
    <input type="password" name="password" id="password" placeholder="Password" />
    <button type="submit" id="submit">Log in</button>
  </form>
  <div id="result"></div>
  <script>
    document.getElementById("login-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const response = await fetch("/login", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          username: document.getElementById("username").value,
          password: document.getElementById("password").value,
        }),
      });
      const body = await response.json();
      document.getElementById("result").textContent =
        response.ok ? "Login successful" : "Login failed: " + body.message;
    });
  </script>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def login_form() -> str:
    return _LOGIN_FORM_HTML


@app.post("/login")
def login(request: LoginRequest) -> JSONResponse:
    importlib.reload(_token_validator_module)
    importlib.reload(_auth_service_module)
    auth_service = _auth_service_module.AuthService(
        user_repository=_users,
        validator=_token_validator_module.TokenValidator(),
    )
    try:
        response = auth_service.login(request.username, request.password)
        return JSONResponse(status_code=200, content={"status": "ok", "token": response.access_token})
    except (_auth_service_module.AuthenticationError, _token_validator_module.TokenValidationError) as exc:
        return JSONResponse(status_code=401, content={"status": "error", "message": str(exc)})


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8001)
