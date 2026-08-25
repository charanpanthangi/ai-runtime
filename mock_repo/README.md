# mock_repo

A small, realistic auth codebase used as the target repository for the AI
runtime demo. This is not part of `ai-runtime-demo`'s own runtime — it's the
"customer codebase" the agent investigates and patches.

## Layout

```
src/
├── config.py                 # secret key, token expiry
├── auth/
│   ├── login_controller.py   # entry point, calls AuthService
│   ├── auth_service.py       # verifies credentials, mints tokens
│   ├── token_validator.py    # encodes/validates access tokens
│   └── models.py             # LoginRequest, LoginResponse, TokenPayload
└── user/
    └── user_repository.py    # in-memory user store (seeded with "alice")
tests/
├── test_login.py
├── test_token_validator.py
└── test_user_repository.py
git_log.json                  # simulated commit history, most recent first
issues.json                   # simulated open issue tracker
```

## Current state: login is broken

Call chain: `LoginController.login()` -> `AuthService.login()` ->
`TokenValidator.validate()`.

The most recent commit (`git_log.json`, commit `a1b2c3d`) added a
requirement to `TokenValidator`: every access token must carry an
`issued_at` claim, or `TokenValidator.validate()` raises
`TokenValidationError`.

`AuthService.login()` was never updated to include that claim when it
builds the claims dict for a new token. It also self-validates every token
it mints before returning it (a defensive check), so the missing claim
surfaces immediately — every login attempt fails with
`TokenValidationError`, even with correct credentials.

**Fix:** in `src/auth/auth_service.py`, add `issued_at` (e.g.
`datetime.now(timezone.utc).isoformat()`) to the `claims` dict built in
`AuthService.login()`.

## Running the tests

From the `ai-runtime-demo` project root:

```bash
uv run python -m pytest mock_repo/tests -v
```

Expected results until the fix is applied:

- `test_login.py` — FAILS (`TokenValidationError` propagates out of login)
- `test_token_validator.py` — FAILS (same root cause)
- `test_user_repository.py` — PASSES (unrelated to the token bug)
