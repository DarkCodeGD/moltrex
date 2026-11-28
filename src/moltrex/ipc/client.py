# SPDX-License-Identifier: GPL-3.0-or-later
"""Talking to the running Moltrex over its local socket (D35): what `moltrex <url>` does when
another Moltrex already holds the instance lock."""

from __future__ import annotations

import socket
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from moltrex.ipc.framing import ProtocolError, receive, send
from moltrex.ipc.server import socket_path


def request(folder: Path, message: Mapping[str, object], timeout: float = 30.0) -> dict[str, Any]:
    """Send one request and return the reply. Raises OSError if nobody is listening (the
    running app may still be starting) and ProtocolError if the reply is broken."""
    if sys.platform == "win32":
        raise OSError("the local socket isn't available on Windows yet")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(str(socket_path(folder)))
        send(sock, message)
        reply = receive(sock)
    if reply is None:
        raise ProtocolError("Moltrex closed the connection without replying")
    return reply
