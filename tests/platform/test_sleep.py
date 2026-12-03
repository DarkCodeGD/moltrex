# SPDX-License-Identifier: GPL-3.0-or-later
"""Asking the desktop portal not to suspend, and letting go (D50). A fake bus stands in: the
real portal is checked by hand on Plasma (see D50)."""

from __future__ import annotations

import logging

import pytest
from jeepney import Message, MessageType, new_error, new_method_return
from jeepney.low_level import HeaderFields

from moltrex.platform import sleep
from moltrex.platform.sleep import SleepInhibitor

HANDLE = "/org/freedesktop/portal/desktop/request/1_42/t1"


class FakeBus:
    def __init__(self, *, refuse: bool = False, close_fails: bool = False) -> None:
        self.sent: list[Message] = []
        self.closed = False
        self.refuse = refuse
        self.close_fails = close_fails

    def send_and_get_reply(self, message: Message, *, timeout: float | None = None) -> Message:
        assert timeout is not None  # a hung portal must never hang Moltrex
        self.sent.append(message)
        if self.refuse or (self.close_fails and member(message) == "Close"):
            return new_error(message, "org.freedesktop.DBus.Error.ServiceUnknown", "s", ("no",))
        if member(message) == "Inhibit":
            return new_method_return(message, "o", (HANDLE,))
        return new_method_return(message)

    def close(self) -> None:
        self.closed = True


def header(message: Message, name: str) -> object:
    return message.header.fields[getattr(HeaderFields, name)]


def member(message: Message) -> str:
    return str(header(message, "member"))


@pytest.fixture(autouse=True)
def on_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sleep.sys, "platform", "linux")


def test_holding_asks_the_portal_to_block_suspend_only() -> None:
    bus = FakeBus()
    inhibitor = SleepInhibitor(lambda: bus)
    assert inhibitor.hold("Downloading files") is True
    (call,) = bus.sent
    assert header(call, "path") == "/org/freedesktop/portal/desktop"
    assert header(call, "interface") == "org.freedesktop.portal.Inhibit"
    assert member(call) == "Inhibit"
    assert header(call, "signature") == "sua{sv}"
    window, flags, options = call.body
    assert (window, flags) == ("", 4)  # suspend only: the screen still locks (8 = idle)
    assert options == {"reason": ("s", "Downloading files")}
    assert inhibitor.held and not bus.closed  # the connection IS the inhibition


def test_holding_twice_asks_once() -> None:
    buses: list[FakeBus] = []

    def connect() -> FakeBus:
        buses.append(FakeBus())
        return buses[-1]

    inhibitor = SleepInhibitor(connect)
    assert inhibitor.hold("a") and inhibitor.hold("b")
    assert len(buses) == 1 and len(buses[0].sent) == 1


def test_releasing_closes_the_request_and_then_the_connection() -> None:
    bus = FakeBus()
    inhibitor = SleepInhibitor(lambda: bus)
    inhibitor.hold("Downloading files")
    inhibitor.release()
    close = bus.sent[-1]
    assert member(close) == "Close"
    assert header(close, "path") == HANDLE
    assert header(close, "interface") == "org.freedesktop.portal.Request"
    assert bus.closed and not inhibitor.held
    inhibitor.release()  # nothing held: harmless
    assert len(bus.sent) == 2


def test_a_failed_close_still_drops_the_connection() -> None:
    bus = FakeBus(close_fails=True)
    inhibitor = SleepInhibitor(lambda: bus)
    inhibitor.hold("x")
    inhibitor.release()
    assert bus.closed and not inhibitor.held


def test_no_portal_is_logged_once_and_harmless(caplog: pytest.LogCaptureFixture) -> None:
    refusing = FakeBus(refuse=True)
    inhibitor = SleepInhibitor(lambda: refusing)
    with caplog.at_level(logging.WARNING):
        assert inhibitor.hold("x") is False
        assert inhibitor.hold("x") is False
    assert refusing.closed and not inhibitor.held
    assert len([r for r in caplog.records if "awake" in r.getMessage()]) == 1

    def no_bus() -> FakeBus:
        raise FileNotFoundError("no session bus")

    assert SleepInhibitor(no_bus).hold("x") is False


def test_other_systems_are_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sleep.sys, "platform", "win32")

    def never() -> FakeBus:
        raise AssertionError("no D-Bus on Windows")

    assert SleepInhibitor(never).hold("x") is False


def test_replies_are_real_dbus_messages() -> None:
    """The fake answers with jeepney's own message types, so a wrong signature or reply shape
    fails here the same way it would against the real portal."""
    bus = FakeBus()
    SleepInhibitor(lambda: bus).hold("x")
    assert bus.sent[0].header.message_type is MessageType.method_call
