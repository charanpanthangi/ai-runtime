"""Start Arize Phoenix OSS locally so the harness's OTLP exporter (see
src/observability/tracer.py, which points at http://localhost:6006/v1/traces)
has somewhere to send spans. Phoenix's own UI is served on the same port.

Phoenix's CLI (`python -m phoenix.server.main serve`) has no --port flag --
the port is set via the PHOENIX_PORT environment variable instead (6006 is
also its own default, but this pins it explicitly rather than relying on
that not changing).

Run with: uv run python scripts/start_phoenix.py
"""

from __future__ import annotations

import os
import subprocess
import sys

PORT = 6006


def main() -> int:
    print(f"Starting Arize Phoenix on http://localhost:{PORT} ...")
    print("Press Ctrl+C to stop.\n")

    env = {**os.environ, "PHOENIX_PORT": str(PORT)}
    proc = subprocess.Popen([sys.executable, "-m", "phoenix.server.main", "serve"], env=env)

    try:
        return proc.wait()
    except KeyboardInterrupt:
        print("\nStopping Phoenix...")
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
        print("Phoenix stopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
