"""`grtl setup`: changing draw.io's settings without harming them. (Starting the real
app is not tested here.)"""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import threading
from pathlib import Path
from typing import Any

import pytest

from graphical_rtl import setup
from graphical_rtl.cli import main
from graphical_rtl.gates import ORDER
from graphical_rtl.setup import Page, merge_configuration, merge_settings, panel_parts
from graphical_rtl.sync import SyncError


def test_panel_has_the_generic_parts() -> None:
    assert {p.title for p in panel_parts()} == {
        "input port", "output port", "net label (name of a top-level port)", "constant",
        "junction (a wire branches)", "inverted wire", *ORDER, "stub (module to be written)",
        "input pin of a stub (drop it on one)", "output pin of a stub (drop it on one)",
        "concat (joins signals; the top one is the high end)", "input of a concat (drop it on one)"}


OTHER: dict[str, Any] = {"title": {"main": "Mine"}, "entries": [{"id": "mine", "libs": []}]}


def test_configuration_is_merged() -> None:
    old = json.dumps({"defaultAdaptiveColors": "auto", "libraries": [OTHER], "名前": "値"})
    new = json.loads(merge_configuration(old))
    assert new["defaultAdaptiveColors"] == "auto" and new["名前"] == "値"
    assert new["libraries"][0] == OTHER and new["libraries"][1]["entries"][0]["id"] == "grtl"
    assert merge_configuration(json.dumps(new)) == json.dumps(new, ensure_ascii=False)  # once
    assert json.loads(merge_configuration(json.dumps(new), add=False)) == json.loads(old)


def test_configuration_from_nothing() -> None:
    assert [e["id"] for e in json.loads(merge_configuration(None))["libraries"][0]["entries"]] == ["grtl"]
    assert json.loads(merge_configuration(merge_configuration(None), add=False)) == {}


def test_older_parts_are_replaced() -> None:
    old = json.loads(merge_configuration(None))
    old["libraries"][0]["entries"][0]["libs"][0]["data"] = []
    new = json.loads(merge_configuration(json.dumps(old)))
    assert len(new["libraries"]) == 1 and new["libraries"][0]["entries"][0]["libs"][0]["data"]


def test_settings_are_merged() -> None:
    old = json.dumps({"language": "ja", "libraries": "general;uml;electrical"})
    new = json.loads(merge_settings(old))
    assert new == {"language": "ja", "libraries": "grtl;general;uml;electrical"}
    assert json.loads(merge_settings(json.dumps(new))) == new
    assert json.loads(merge_settings(json.dumps(new), add=False)) == json.loads(old)
    assert json.loads(merge_settings(None))["libraries"].startswith("grtl;general;")


@pytest.mark.parametrize("bad", ["{not json", "[]", '"x"', '{"libraries": "x"}'])
def test_unexpected_settings_are_left_alone(bad: str) -> None:
    with pytest.raises(SyncError, match="nothing was changed"):
        merge_configuration(bad)


def test_print(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["setup", "--print"]) == 0
    assert json.loads(capsys.readouterr().out)["libraries"][0]["title"] == {"main": "graphical-rtl"}


def test_without_drawio(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def none() -> None:
        return None

    monkeypatch.setattr(setup, "find_drawio", none)
    assert main(["setup"]) == 1
    assert "was not found" in capsys.readouterr().err


def test_while_drawio_is_running(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def exe() -> Path:
        return Path("/bin/false")

    def running(_e: Path, _p: Path | None) -> bool:
        return True

    monkeypatch.setattr(setup, "find_drawio", exe)
    monkeypatch.setattr(setup, "is_running", running)
    assert main(["setup"]) == 1
    assert "draw.io is running: close it and try again" in capsys.readouterr().err


def test_only_this_machine() -> None:
    with pytest.raises(SyncError, match="unexpected debugging address"):
        Page("ws://example.com:80/devtools/page/1")


class Server(threading.Thread):
    """A page with a localStorage, speaking just enough of the protocol."""

    def __init__(self, keep: bool = True):
        super().__init__(daemon=True)
        self.store: dict[str, str] = {}
        self.keep = keep
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.url = f"ws://127.0.0.1:{self.sock.getsockname()[1]}/devtools/page/X"
        self.start()

    def run(self) -> None:
        c, _ = self.sock.accept()
        f = c.makefile("rwb")
        key = b""
        while (line := f.readline().strip()):
            if line.lower().startswith(b"sec-websocket-key:"):
                key = line.split(b":", 1)[1].strip()
        accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        f.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        f.flush()
        while len(head := f.read(2)) == 2:
            n = head[1] & 0x7F
            n = struct.unpack(">H", f.read(2))[0] if n == 126 else struct.unpack(">Q", f.read(8))[0] if n == 127 else n
            mask = f.read(4)
            req = json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(f.read(n))))
            js: str = req["params"]["expression"]
            value: object = None
            args = json.loads("[" + js[js.index("(") + 1:-1] + "]")
            if js.startswith("localStorage.getItem"):
                value = self.store.get(args[0])
            elif self.keep:
                self.store[args[0]] = args[1]
            self.send(f, json.dumps({"method": "Some.event", "params": {}}))  # to be skipped
            self.send(f, json.dumps({"id": req["id"], "result": {"result": {"value": value}}}))

    def send(self, f: Any, text: str) -> None:
        d = text.encode()
        for i, part in enumerate((d[:5], d[5:])):  # in two fragments
            n = len(part)
            size = bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n)
            f.write(bytes([0x01 if i == 0 else 0x80]) + size + part)
        f.flush()


@pytest.mark.parametrize("size", [0, 10, 125, 126, 200, 65535, 65536, 200_000])
def test_talking_to_the_page(size: int) -> None:
    s = Server()
    p = Page(s.url)
    value = ("日本\"'\\\n" * (size // 6 + 1))[:size]
    assert p.get("k") is None
    p.set("k", value)
    assert s.store == {"k": value} and p.get("k") == value
    p.close()


def test_setting_that_is_not_kept() -> None:
    s = Server(keep=False)
    with pytest.raises(SyncError, match="did not keep"):
        Page(s.url).set("k", "v")
