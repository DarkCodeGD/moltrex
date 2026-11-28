#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 0 spike: a stand-in for the Moltrex app. Listens on a Unix socket in $XDG_RUNTIME_DIR
(per-user, 0700) and logs every message the native host forwards, one JSON per line."""
import json, os, socket, sys
from pathlib import Path

SOCK = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "moltrex-spike.sock"
LOG = Path(sys.argv[1]) if len(sys.argv) > 1 else None
SOCK.unlink(missing_ok=True)
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(str(SOCK)); os.chmod(SOCK, 0o600); srv.listen()
print(f"listening on {SOCK}", flush=True)
while True:
    conn, _ = srv.accept()
    with conn, conn.makefile("rwb") as f:
        msg = json.loads(f.readline())
        print("GOT", json.dumps(msg), flush=True)
        if LOG:
            with LOG.open("a") as log: log.write(json.dumps(msg) + "\n")
        f.write((json.dumps({"ok": True, "app": "moltrex-spike", "echo": msg.get("from")}) + "\n").encode()); f.flush()
