"""`grtl setup`: the generic parts in draw.io's own shape panel, once and for all.

draw.io keeps shape libraries in its configuration (Extras > Configuration, stored by
the app itself). It has no command line for that, so it is started for a moment with a
debugging connection on a port only this machine can reach, the two settings concerned
are changed, and it is closed again. `--print` gives the same for pasting by hand.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from .drawio import compress
from .library import (
    Part,
    concat_parts,
    generic_parts,
    inverted_wire,
    module_parts,
    stub_parts,
)
from .svlib import Filelist, SvLibrary
from .sync import Log, SyncError

LIB_ID = "grtl"
TITLE = "graphical-rtl"
CONFIG_KEY = ".configuration"  # what Extras > Configuration edits
SETTINGS_KEY = ".drawio-config"  # which libraries are shown
BY_HAND = "by hand: `grtl setup --print`, see README (左パネルへの登録)"

Json = dict[str, object]


def panel_parts() -> list[Part]:
    """The parts that are the same for every design."""
    return [*generic_parts(), inverted_wire(), *module_parts(SvLibrary(Filelist()), []), *concat_parts(),
            *stub_parts()]


def library_entry() -> Json:
    data = [{"xml": compress(ET.tostring(p.model, encoding="unicode")), "w": p.w, "h": p.h, "title": p.title,
             "aspect": "fixed"} for p in panel_parts()]
    title = {"main": TITLE}
    return {"title": title, "entries": [{"id": LIB_ID, "title": title, "desc": {"main": "graphical-rtl parts"},
                                         "libs": [{"title": title, "data": data}]}]}


def _object(text: str | None) -> Json:
    try:
        v: object = json.loads(text or "{}")
    except ValueError as e:
        raise SyncError(f"draw.io's settings are not readable, nothing was changed ({e})") from e
    if not isinstance(v, dict):
        raise SyncError("draw.io's settings are not what was expected, nothing was changed")
    return cast(Json, v)


def _is_ours(entry: object) -> bool:
    entries = cast(Json, entry).get("entries") if isinstance(entry, dict) else None
    return isinstance(entries, list) and any(
        isinstance(e, dict) and cast(Json, e).get("id") == LIB_ID for e in cast(list[object], entries))


def merge_configuration(old: str | None, add: bool = True) -> str:
    """The configuration with our library (or without); everything else as it was."""
    conf = _object(old)
    libs = conf.get("libraries", [])
    if not isinstance(libs, list):
        raise SyncError("draw.io's 'libraries' setting is not what was expected, nothing was changed")
    others = [x for x in cast(list[object], libs) if not _is_ours(x)]
    new = others + ([library_entry()] if add else [])
    if new:
        conf["libraries"] = new
    else:
        conf.pop("libraries", None)
    return json.dumps(conf, ensure_ascii=False)


def merge_settings(old: str | None, add: bool = True) -> str:
    """The libraries shown in the panel, with ours first (or without it)."""
    conf = _object(old)
    shown = conf.get("libraries")
    if not isinstance(shown, str):
        return json.dumps({**conf, "libraries": f"{LIB_ID};general;uml;er;bpmn;flowchart;basic;arrows2"}
                          if add else conf, ensure_ascii=False)
    names = [x for x in shown.split(";") if x and x != LIB_ID]
    conf["libraries"] = ";".join(([LIB_ID] if add else []) + names)
    return json.dumps(conf, ensure_ascii=False)


# -- draw.io ---------------------------------------------------------------------------


def find_drawio() -> Path | None:
    places = {
        "darwin": [Path("/Applications/draw.io.app/Contents/MacOS/draw.io"),
                   Path.home() / "Applications/draw.io.app/Contents/MacOS/draw.io"],
        "win32": [Path(os.environ.get(v, "")) / "draw.io/draw.io.exe" for v in ("ProgramFiles", "LOCALAPPDATA")],
    }.get(sys.platform, [])
    found = next((p for p in places if p.is_file()), None)
    if found is None and sys.platform != "darwin":
        exe = shutil.which("drawio")
        found = Path(exe) if exe else None
    return found


def is_running(exe: Path, profile: Path | None) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe.name}"], check=False, capture_output=True, text=True,
                             errors="replace").stdout
        return exe.name.lower() in out.lower()
    out = subprocess.run(["ps", "-axo", "command="], check=False, capture_output=True, text=True).stdout
    # Helper processes have another name; one with a profile of its own is another draw.io.
    mine = [line for line in out.splitlines() if line.split(" --")[0].strip().startswith(str(exe))]
    return any((f"--user-data-dir={profile}" in x) if profile else "--user-data-dir=" not in x for x in mine)


class Page:
    """A page of the app, over the DevTools protocol (a minimal WebSocket client)."""

    def __init__(self, url: str):
        m = re.fullmatch(r"ws://(127\.0\.0\.1|localhost):(\d+)(/.*)", url)
        if m is None:
            raise SyncError(f"unexpected debugging address {url}")
        self.s = socket.create_connection((m.group(1), int(m.group(2))), timeout=20)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {m.group(3)} HTTP/1.1\r\nHost: {m.group(1)}:{m.group(2)}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.s.recv(1)
            if not chunk:
                raise SyncError("draw.io closed the connection")
            head += chunk
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise SyncError("draw.io refused the connection")
        self.n = 0

    def _read(self, n: int) -> bytes:
        out = b""
        while len(out) < n:
            chunk = self.s.recv(n - len(out))
            if not chunk:
                raise SyncError("draw.io closed the connection")
            out += chunk
        return out

    def _send(self, text: str) -> None:
        data, mask = text.encode(), os.urandom(4)
        n = len(data)
        head = bytes([0x81, 0x80 | n]) if n < 126 else (
            bytes([0x81, 0x80 | 126]) + struct.pack(">H", n) if n < 65536
            else bytes([0x81, 0x80 | 127]) + struct.pack(">Q", n))
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _receive(self) -> str:
        out = b""
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = int(struct.unpack(">H", self._read(2))[0])
            elif n == 127:
                n = int(struct.unpack(">Q", self._read(8))[0])
            data = self._read(n)
            if b0 & 0x0F in (0, 1):
                out += data
                if b0 & 0x80:
                    return out.decode()

    def call(self, method: str, **params: object) -> Json:
        self.n += 1
        self._send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = cast(Json, json.loads(self._receive()))
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise SyncError(f"draw.io: {msg['error']}")
                return cast(Json, msg.get("result", {}))

    def run(self, js: str) -> object:
        r = self.call("Runtime.evaluate", expression=js, returnByValue=True)
        if "exceptionDetails" in r:
            raise SyncError("draw.io could not run the request")
        return cast(Json, r.get("result", {})).get("value")

    def get(self, key: str) -> str | None:
        v = self.run(f"localStorage.getItem({json.dumps(key)})")
        return v if isinstance(v, str) else None

    def set(self, key: str, value: str) -> None:
        self.run(f"localStorage.setItem({json.dumps(key)}, {json.dumps(value)})")
        if self.get(key) != value:
            raise SyncError("draw.io did not keep the setting")

    def close(self) -> None:
        self.s.close()


def _until(what: Callable[[], object], seconds: float) -> object:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        v = what()
        if v:
            return v
        time.sleep(0.2)
    return None


def _backup_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home())))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return base / "graphical-rtl"


@contextmanager
def drawio_window(exe: Path, profile: Path | None = None, file: Path | None = None) -> Generator[Page]:
    """The window of a draw.io started for this, which is closed again afterwards."""
    args = [str(exe), "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1"]
    args += [f"--user-data-dir={profile}"] if profile else []
    args += [str(file)] if file else []
    app = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
    try:
        browser, page = _connect(app)
        try:
            yield page
        finally:
            page.close()
            try:
                browser.call("Browser.close")
            except (SyncError, OSError):
                pass
            browser.close()
    finally:
        try:
            app.wait(timeout=10)
        except subprocess.TimeoutExpired:
            app.terminate()
            try:
                app.wait(timeout=5)
            except subprocess.TimeoutExpired:
                app.kill()


def _connect(app: subprocess.Popen[str]) -> tuple[Page, Page]:
    said: list[str] = []

    def listen() -> None:  # to the end, so that the app never waits for us to read
        for line in app.stderr or ():
            said.append(line)  # noqa: PERF402 - one at a time: it is read while it grows

    threading.Thread(target=listen, daemon=True).start()

    def address() -> str | None:
        m = re.search(r"DevTools listening on (ws://\S+)", "".join(said))
        return m.group(1) if m else None

    url = _until(address, 30)
    if not isinstance(url, str):
        raise SyncError(f"draw.io did not open a debugging connection. Register the parts {BY_HAND}")
    base = url.replace("ws://", "http://").split("/devtools/")[0]

    def window() -> Json | None:
        try:
            with urllib.request.urlopen(f"{base}/json", timeout=5) as r:
                pages = cast(list[Json], json.loads(r.read()))
        except OSError:
            return None
        return next((p for p in pages if p.get("type") == "page" and "index.html" in str(p.get("url"))), None)

    found = _until(window, 30)
    if not isinstance(found, dict):
        raise SyncError(f"draw.io did not show a window. Register the parts {BY_HAND}")
    page = Page(str(cast(Json, found)["webSocketDebuggerUrl"]))
    # Only once the app is up: it writes its own settings while starting.
    if not _until(lambda: page.run("document.readyState === 'complete' && typeof App === 'function' && "
                                   "!!document.querySelector('.geDiagramContainer, .geDialog')"), 30):
        raise SyncError(f"draw.io did not start up. Register the parts {BY_HAND}")
    time.sleep(1)
    return Page(url), page


def change_settings(exe: Path, log: Log, add: bool, profile: Path | None = None,
                    backups: Path | None = None) -> bool:
    """Start draw.io, put the library in (or take it out), close it. False: nothing to do."""
    if is_running(exe, profile):
        raise SyncError("draw.io is running: close it and try again")
    with drawio_window(exe, profile) as p:
        old = {k: p.get(k) for k in (CONFIG_KEY, SETTINGS_KEY)}
        new = {CONFIG_KEY: merge_configuration(old[CONFIG_KEY], add),
               SETTINGS_KEY: merge_settings(old[SETTINGS_KEY], add)}
        if all(_object(old[k]) == _object(new[k]) for k in new):
            return False
        keep = (backups or _backup_dir()) / f"drawio-settings-{time.strftime('%Y%m%d-%H%M%S')}.json"
        keep.parent.mkdir(parents=True, exist_ok=True)
        keep.write_text(json.dumps(old, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        log(f"setup: draw.io's settings as they were: {keep}")
        for k, v in new.items():
            p.set(k, v)
        time.sleep(1)  # localStorage is written out by another process
    return True


def run_setup(log: Log, remove: bool = False, profile: Path | None = None, backups: Path | None = None) -> None:
    exe = find_drawio()
    if exe is None:
        raise SyncError(f"draw.io was not found. Register the parts {BY_HAND}")
    try:
        changed = change_settings(exe, log, not remove, profile, backups)
    except OSError as e:
        raise SyncError(f"could not talk to draw.io ({e}). Register the parts {BY_HAND}") from e
    what = "removed from" if remove else "added to"
    log(f"setup: '{TITLE}' {what} draw.io's shape panel" if changed
        else f"setup: nothing to do ('{TITLE}' is {'not there' if remove else 'already there'})")


def print_setup() -> str:
    """For pasting into Extras > Configuration by hand."""
    return json.dumps({"libraries": [library_entry()]}, indent=1, ensure_ascii=False)
