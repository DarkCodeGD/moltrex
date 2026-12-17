# SPDX-License-Identifier: GPL-3.0-or-later
"""docs/PROTOCOL.md, docs/protocol.schema.json and ipc/protocol.py describe one contract (D59).

Once the extensions are in the stores this contract is frozen, so drift between the three is a
bug: every example in the document must match the schema, every message the app receives must
parse, what the app writes must match the schema, and anything the schema forbids in a message
to the app must be refused by the parser too.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from moltrex.ipc import protocol
from moltrex.ipc.framing import ProtocolError

DOCS = Path(__file__).parents[2] / "docs"
SCHEMA: dict[str, Any] = json.loads((DOCS / "protocol.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
DOCUMENT = (DOCS / "PROTOCOL.md").read_text(encoding="utf-8")
EXAMPLES: list[dict[str, Any]] = [
    json.loads(block) for block in re.findall(r"```json\n(.*?)```", DOCUMENT, re.S)
]

#: What the app receives (the parser's side of the contract); the rest the app only sends.
TO_APP = {
    "hello", "catch", "withdraw", "add", "get_rules", "set_rules", "get_status", "show", "ping",
    "open", "page_opened",
}  # fmt: skip


def schema_types() -> set[str]:
    defs = SCHEMA["$defs"]
    names = [ref["$ref"].rsplit("/", 1)[1] for ref in SCHEMA["oneOf"]]
    return {defs[name]["properties"]["type"]["const"] for name in names}


def table_types() -> set[str]:
    """The message column and the reply column of PROTOCOL.md's "Messages" table."""
    section = DOCUMENT.split("## Messages", 1)[1].split("\n### ", 1)[0]
    rows = [line.split("|")[1:-1] for line in section.splitlines() if line.startswith("| `")]
    return {
        name for row in rows for cell in (row[0], row[3]) for name in re.findall(r"`(\w+)`", cell)
    }


def test_the_schema_is_a_valid_json_schema() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def test_the_document_the_schema_and_the_examples_name_the_same_messages() -> None:
    assert table_types() == schema_types()
    # Every message has an example, except `open`, which only a second launch sends.
    assert {m["type"] for m in EXAMPLES} == schema_types() - {"open", "opened"}


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda m: f"{m['type']}")
def test_every_example_matches_the_schema(example: dict[str, Any]) -> None:
    errors = [e.message for e in VALIDATOR.iter_errors(example)]
    assert errors == []


@pytest.mark.parametrize(
    "example", [m for m in EXAMPLES if m["type"] in TO_APP], ids=lambda m: f"{m['type']}"
)
def test_every_example_the_app_receives_parses(example: dict[str, Any]) -> None:
    protocol.parse(example)


def _what_the_app_writes() -> list[dict[str, Any]]:
    def refused(message: dict[str, object]) -> dict[str, object]:
        with pytest.raises(ProtocolError) as caught:
            protocol.parse(message)
        return protocol.error_for(caught.value)

    return [
        protocol.reply("pong", app="moltrex", version="0.1.0"),
        protocol.reply("pong", re=4, app="moltrex", version="0.1.0"),
        protocol.reply("shown"),
        protocol.reply("opened", re=2, added=["a1"], failed=[{"url": "x:", "message": "No."}]),
        refused({"v": 1, "type": "format_disk", "id": 3}),
        refused({"v": 1, "type": "catch", "id": 3}),
        refused({"v": 1, "type": "hello", "id": 1, "accepts": [2], "client": "x"}),
        refused({"v": 1, "type": "set_rules", "id": 5, "changes": {"when": "sometimes"}}),
        refused({"v": "one"}),
        protocol.error("Moltrex couldn't do that.", code="failed", re=9),
    ]


@pytest.mark.parametrize("message", _what_the_app_writes(), ids=lambda m: str(m["type"]))
def test_what_the_app_writes_matches_the_schema(message: dict[str, Any]) -> None:
    assert [e.message for e in VALIDATOR.iter_errors(message)] == []


CATCH: dict[str, Any] = next(m for m in EXAMPLES if m["type"] == "catch")


def _catch_with(**download: object) -> dict[str, object]:
    return {**CATCH, "download": {**CATCH["download"], **download}}


def _cookie_with(**cookie: object) -> dict[str, object]:
    return _catch_with(cookies=[{**CATCH["download"]["cookies"][0], **cookie}])


@pytest.mark.parametrize(
    "message",
    [
        {"v": 1, "type": "catch", "download": CATCH["download"]},  # a request without an id
        {"v": 1, "type": "catch", "id": 0, "download": CATCH["download"]},
        {"v": 1, "type": "catch", "id": True, "download": CATCH["download"]},
        {"v": 1, "type": "catch", "id": 2**53, "download": CATCH["download"]},
        {"v": 1, "type": "catch", "id": 2},
        _catch_with(url=""),
        _catch_with(url=None),
        _catch_with(url="https://a.test/" + "x" * 70_000),
        _catch_with(size=-5),
        _catch_with(size=1.5),
        _catch_with(size=True),
        _catch_with(size=2**53),
        _catch_with(private="no"),
        _catch_with(filename="x" * 1025),
        _catch_with(cookies="session=1"),
        _cookie_with(value=None),
        _cookie_with(name=""),
        _cookie_with(domain=""),
        _cookie_with(expires=True),
        _cookie_with(expires=-1),
        _cookie_with(secure="yes"),
        _catch_with(headers={"user-agent": 42}),
        {"v": 1, "type": "add", "id": 3, "downloads": []},
        {"v": 1, "type": "add", "id": 3, "downloads": [{"url": "https://a.test"}] * 1001},
        {"v": 1, "type": "hello", "id": 1, "accepts": [], "client": "x"},
        {"v": 1, "type": "hello", "id": 1, "accepts": [0], "client": "x"},
        {"v": 1, "type": "hello", "id": 1, "accepts": [1]},
        {"v": 1, "type": "hello", "accepts": [1], "client": "x"},
        {"v": 1, "type": "hello", "id": 1, "accepts": [1], "client": "x", "start": "yes"},
        {"v": 1, "type": "get_status"},
        {"v": 1, "type": "get_rules"},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"colour": "red"}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"when": "sometimes"}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"min_size": -1}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"min_size": True}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"skip_types": [".pdf"]}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"skip_types": ["PDF"]}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"sites": [{"site": "a.test"}]}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"bypass_key": "meta"}},
        {"v": 1, "type": "set_rules", "id": 5, "changes": {"context_menu": 1}},
        {"v": 1, "type": "withdraw"},
        {"v": 1, "type": "withdraw", "catch": "2"},
        {"v": 1, "type": "page_opened", "ok": True},
        {"v": 1, "type": "page_opened", "re": 1, "ok": "yes"},
        {"v": 1, "type": "open", "urls": []},
        {"v": 1, "type": "show", "activation_token": "a=b"},
    ],
)
def test_what_the_schema_forbids_the_parser_refuses(message: dict[str, Any]) -> None:
    assert not VALIDATOR.is_valid(message)
    with pytest.raises(ProtocolError):
        protocol.parse(message)
