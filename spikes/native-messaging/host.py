#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 0 spike: the native-messaging host stub (D6). The browser starts this per connection;
it reads one length-prefixed JSON message from stdin, forwards it to the app's Unix socket,
and writes the app's reply back to the browser in the same framing."""
import json, os, socket, struct, sys
from pathlib import Path

SOCK = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "moltrex-spike.sock"

def read_msg():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4: return None
    (n,) = struct.unpack("<I", raw)
    if n > 1024 * 1024: raise ValueError("message too large")  # browsers cap at 1 MB to host anyway
    return json.loads(sys.stdin.buffer.read(n))

def write_msg(obj):
    data = json.dumps(obj).encode()
    sys.stdout.buffer.write(struct.pack("<I", len(data)) + data); sys.stdout.buffer.flush()

# Trace line: proves the browser actually launched us (and with which caller argv).
with (SOCK.parent / "moltrex-spike-host.trace").open("a") as t:
    t.write(f"host started argv={sys.argv[1:]}\n")
msg = read_msg()
if msg is not None:
    msg["host_env"] = {"flatpak": os.path.exists("/.flatpak-info"), "sock": str(SOCK)}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5); s.connect(str(SOCK))
            s.sendall((json.dumps(msg) + "\n").encode())
            write_msg(json.loads(s.makefile("rb").readline()))
    except OSError as e:
        write_msg({"ok": False, "error": f"app not reachable: {e}"})
