"""The real draw.io, operated with mouse and keyboard.

Everything that changes a diagram goes through input events; the page is only asked
where things are. A thing is named as in the YAML: "clk" (port, net label, constant),
"u_and" (block), "u_and.y" (pin); a part that was just placed is "u_and?". Pins without
a name are numbered from the top: "u_cat?.input0".
"""

from __future__ import annotations

import base64
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

from graphical_rtl.setup import Page, panel_parts

Point = tuple[float, float]
CTRL = 4 if sys.platform == "darwin" else 2  # Cmd / Ctrl
SIZE = (1900, 1100)
EMPTY = (1630, 1040)  # keep the diagrams away from here
BAND = "^(ファイルが変更されました|The file has been changed|File changed)"

# The graph is reachable only from inside the app: remember it when it is used.
HOOK = """(() => { for (const n of ['fireMouseEvent', 'updateMouseEvent', 'getCellAt']) {
  const o = Graph.prototype[n] || mxGraph.prototype[n];
  Graph.prototype[n] = function () {
    if (this.container && this.container.classList.contains('geDiagramContainer')) window.__grtl = this;
    return o.apply(this, arguments) } } })()"""

CELLS = """(() => { const g = window.__grtl, r = g.container.getBoundingClientRect();
const dx = r.left - g.container.scrollLeft, dy = r.top - g.container.scrollTop;
return Object.values(g.model.cells).map(c => { const s = g.view.getState(c), v = c.value;
  return {id: c.id, parent: c.parent && c.parent.id, source: c.source && c.source.id, target: c.target && c.target.id,
    attrs: v && v.attributes ? Object.fromEntries([...v.attributes].map(a => [a.name, a.value])) : {},
    style: c.style || '', edge: !!c.edge, selected: g.isCellSelected(c),
    box: s && [s.x + dx, s.y + dy, s.width, s.height],
    points: s && s.absolutePoints && s.absolutePoints.filter(p => p).map(p => [p.x + dx, p.y + dy])} }) })()"""

# The middle of the part in the panel, and whether the panel is open; or of its title.
PANEL = """(() => { const t = [...document.querySelectorAll('.geSidebarContainer .geTitle')]
  .filter(e => e.offsetParent).find(e => e.textContent === 'graphical-rtl');
const a = t.nextElementSibling && t.nextElementSibling.querySelectorAll('a.geItem')[%d];
const b = (a && a.offsetParent ? a : t).getBoundingClientRect();
return [!!(a && a.offsetParent), b.x + b.width / 2, b.y + b.height / 2] })()"""

TEXT = """(() => { const said = e => %s.test(e.textContent.trim());
const e = [...document.querySelectorAll('button, a, div')].find(e => e.offsetWidth > 20 && said(e) && ![...e.children].some(said));
if (!e) return null; const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2] })()"""


@dataclass
class Cell:
    id: str
    parent: str | None
    source: str | None
    target: str | None
    attrs: dict[str, str]
    style: str
    edge: bool
    selected: bool
    box: list[float] | None
    points: list[list[float]] | None
    pins: list[Cell] = field(default_factory=list[Any])
    in_tray: bool = False

    def at(self, fx: float = 0.5, fy: float = 0.5) -> Point:
        assert self.box is not None
        x, y, w, h = self.box
        return x + w * fx, y + h * fy

    def names(self) -> set[str]:
        return {self.id, *(self.attrs.get(a, "") for a in ("grtl", "name", "instance", "value"))}


class App:
    def __init__(self, page: Page):
        self.page = page
        page.call("Emulation.setDeviceMetricsOverride", width=SIZE[0], height=SIZE[1], deviceScaleFactor=1, mobile=False)
        time.sleep(2)
        page.run(HOOK)
        self.move((600, 940))
        self.move((605, 945))

    # -- mouse and keyboard
    def _mouse(self, kind: str, p: Point, down: int = 0, mod: int = 0, n: int = 1) -> None:
        self.page.call("Input.dispatchMouseEvent", type=kind, x=p[0], y=p[1], modifiers=mod, clickCount=n,
                       button="none" if kind == "mouseMoved" and not down else "left", buttons=down)

    def move(self, p: Point) -> None:
        self._mouse("mouseMoved", p)
        time.sleep(0.1)

    def click(self, p: Point, n: int = 1) -> None:
        self.move(p)
        for i in range(1, n + 1):
            self._mouse("mousePressed", p, 1, n=i)
            self._mouse("mouseReleased", p, n=i)
        time.sleep(0.25)

    def blank(self) -> None:
        self.click(EMPTY)

    def drag(self, a: Point, b: Point, mod: int = 0) -> None:
        self.move((a[0] - 4, a[1]))
        self.move(a)
        time.sleep(0.25)
        self._mouse("mousePressed", a, 1, mod)
        for i in range(1, 15):
            self._mouse("mouseMoved", (a[0] + (b[0] - a[0]) * i / 14, a[1] + (b[1] - a[1]) * i / 14), 1, mod)
            time.sleep(0.02)
        time.sleep(0.35)
        self._mouse("mouseReleased", b, 0, mod)
        time.sleep(0.3)

    def type(self, text: str) -> None:
        self.page.call("Input.insertText", text=text)
        time.sleep(0.2)

    def key(self, key: str, vk: int, mod: int = 0) -> None:
        for kind in ("rawKeyDown", "keyUp"):
            self.page.call("Input.dispatchKeyEvent", type=kind, key=key, windowsVirtualKeyCode=vk,
                           nativeVirtualKeyCode=vk, modifiers=mod, code=f"Key{key.upper()}" if len(key) == 1 else key)
        time.sleep(0.3)

    # -- where things are
    def cells(self) -> list[Cell]:
        found: Any = self.page.run(CELLS)
        cells = {c["id"]: Cell(**c) for c in found}
        for c in cells.values():
            if c.parent in cells and c.attrs.get("grtl") == "pin" and c.box:
                cells[c.parent].pins.append(c)
            up = c
            while up.parent in cells and not c.in_tray:
                c.in_tray = up.attrs.get("grtl") == "tray"
                up = cells[up.parent]
        return list(cells.values())

    def find(self, name: str, tray: bool = False) -> Cell:
        inst, _, pin = name.partition(".")
        hits = [c for c in self.cells() if not c.edge and c.box and c.in_tray == tray and inst in c.names()]
        if pin:
            hits = [p for c in hits for p in c.pins if p.attrs.get("port") == pin] or [
                p for c in hits for d in ("input", "output")
                for i, p in enumerate(sorted((p for p in c.pins if p.attrs.get("dir") == d), key=lambda p: p.at()[1]))
                if pin == f"{d}{i}"]
        assert hits, f"{name} is not in the diagram"
        return hits[-1]

    def edge(self, pin: str) -> Cell:
        drawn = next((c for c in self.cells() if c.id == f"wire:{pin}"), None)  # by grtl: also where the pin is gone
        p = None if drawn else self.find(pin)
        return drawn or next(c for c in self.cells() if c.edge and p and p.id in (c.source, c.target))

    def path(self, pin: str, block: str) -> list[tuple[int, int]]:
        """A wire's bends, as seen from a block (in 1/20 of its width): the same however far the view is zoomed."""
        (x, y), w = self.find(block).at(0, 0), (self.find(block).box or [0, 0, 1])[2]
        return [(round((px - x) / w * 20), round((py - y) / w * 20)) for px, py in self.edge(pin).points or []]

    def text(self, regex: str) -> Point | None:
        """Where a button (or a line of text) is."""
        found: Any = self.page.run(TEXT % f"/{regex}/")
        return (found[0], found[1]) if found else None

    # -- what a person does
    def put(self, part: str, x: float, y: float, name: str | None = None) -> None:
        """Drag a part from the panel; `name`: then double-click it and type this."""
        i = next(i for i, p in enumerate(panel_parts()) if p.title.startswith(part))
        spot: Any = self.page.run(PANEL % i)
        if not spot[0]:
            self.click((spot[1], spot[2]))
            time.sleep(1.5)
            spot = self.page.run(PANEL % i)
        self.drag((spot[1], spot[2]), (x, y))
        placed = next(c for c in self.cells() if c.selected)
        self.blank()
        if name is not None:
            self.write(placed.at(), name)

    def write(self, at: Point, text: str) -> None:
        self.blank()
        self.click(at, 2)
        self.type(text)
        self.blank()

    def wire(self, a: str, b: str) -> None:
        """From the right end of one thing to the left end of another."""
        self.drag(self.find(a).at(1), self.find(b).at(0.1))
        self.blank()

    def middle_of_wire(self, pin: str, vertical: bool = False) -> Point:
        """The middle of its longest stretch."""
        pts = self.edge(pin).points or []
        (ax, ay), (bx, by) = max((s for s in pairwise(pts) if not vertical or s[0][0] == s[1][0]),
                                 key=lambda s: abs(s[0][0] - s[1][0]) + abs(s[0][1] - s[1][1]))
        return (ax + bx) / 2, (ay + by) / 2

    def write_on_wire(self, pin: str, text: str) -> None:
        self.write(self.middle_of_wire(pin), text)

    def shift(self, name: str, dx: float, dy: float) -> None:
        """Drag a block by the bottom of its box, where there are no pins."""
        x, y = self.find(name).at(0.5, 0.9)
        self.drag((x, y), (x + dx, y + dy))
        self.blank()

    def delete(self, at: Point) -> None:
        self.click(at)
        self.key("Backspace", 8)

    def set_data(self, name: str, **values: str) -> None:
        """Edit Data: change the value of attributes that are already there."""
        self.blank()
        self.click(self.find(name).at(0.5, 0.9))
        self.key("m", 77, CTRL)
        time.sleep(0.7)
        for attr, value in values.items():
            spot: Any = self.page.run(f"""(() => {{ const r = [...document.querySelectorAll('.geDialog tr, .geDialog div')]
              .find(e => e.children.length > 1 && e.children[0].textContent.replace(/:$/, '') === '{attr}');
              const b = r.querySelector('textarea, input').getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2] }})()""")
            self.click((spot[0], spot[1]), 3)
            self.key("a", 65, CTRL)
            self.type(value)
        ok = self.text("^(適用|Apply)$")
        assert ok is not None
        self.click(ok)
        self.blank()

    def save(self) -> None:
        self.blank()
        self.key("s", 83, CTRL)
        time.sleep(2.5)

    def fit(self) -> None:
        """See all of the diagram."""
        self.key("h", 72, CTRL + 8)
        time.sleep(0.5)

    def reload(self) -> None:
        """The file was written by someone else: click the band that says so."""
        band = self._wait(lambda: self.text(BAND), "draw.io did not notice that the file changed")
        self.click(band)
        self._wait(lambda: not self.text(BAND), "draw.io did not take the file in")
        time.sleep(1)

    def _wait[T](self, what: Callable[[], T | None], otherwise: str) -> T:
        for _ in range(30):
            time.sleep(0.5)
            if found := what():
                return found
        raise AssertionError(otherwise)

    def shot(self, path: Path) -> None:
        path.write_bytes(base64.b64decode(str(self.page.call("Page.captureScreenshot", format="png")["data"])))
