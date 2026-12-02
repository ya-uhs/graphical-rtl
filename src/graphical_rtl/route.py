"""Orthogonal wire routing around shapes.

Wires leave drivers to the right and enter sinks from the left. Each wire is
routed on a 10 px grid with A*, keeping clear of blocks, ports and constants.
Costs: length, bends, crossings with other nets; running along (or turning on)
another net's wire is effectively forbidden so nets never look connected.
Wires of the same net may share segments (a fan-out becomes a tree).

Wires are routed shortest first, then each one is ripped up and routed again
with all the others in place, so early wires can make room for later ones.
"""

from __future__ import annotations

import bisect
import hashlib
import heapq
from dataclasses import dataclass
from itertools import pairwise

from .drawio import Box
from .schema import num

GRID = 10
STUB = 15  # minimum straight run out of a pin
BEND = 40
CROSS = 120
OVERLAP = 5000
PASSES = 3  # first routing + rip-up-and-reroute passes
PAD = 80  # room around the drawing for detours
INF = float("inf")

H, V = 1, 2
# directions: +x, -x, +y, -y
_DX = (1, -1, 0, 0)
_DY = (0, 0, 1, -1)
_REV = (1, 0, 3, 2)
_ORI = (H, H, V, V)

Point = tuple[float, float]


@dataclass(frozen=True)
class Wire:
    key: str  # wire id (sink)
    net: str  # driver key: wires of one net may share segments
    src: Point  # connection point on the driver (wire leaves to the right)
    dst: Point  # connection point on the sink (wire arrives from the left)
    room: float = 0  # straight run into the sink, for what is written on it

    @property
    def src_stub(self) -> Point:
        return (_stub_x(self.src[0], 1), self.src[1])

    @property
    def dst_stub(self) -> Point:
        room = min(self.room, self.dst[0] - self.src[0] - 2 * STUB - GRID)
        return (_stub_x(self.dst[0] - max(room - STUB, 0), -1), self.dst[1])


def route_tag(points: list[tuple[float, float]]) -> str:
    """Fingerprint of auto-routed bends: unchanged on import means 'still automatic'."""
    text = ";".join(f"{num(x)},{num(y)}" for x, y in points)
    return hashlib.sha1(text.encode()).hexdigest()[:10]


def _stub_x(x: float, side: int) -> float:
    if side > 0:
        return -(-(x + STUB) // GRID) * GRID
    return ((x - STUB) // GRID) * GRID


class Router:
    def __init__(self, obstacles: list[Box], wires: list[Wire],
                 bend: float = BEND, cross: float = CROSS,
                 xlim: tuple[float, float] | None = None):
        self.wires = wires
        self.bend = bend
        self.cross = cross
        stubs = [w.src_stub for w in wires] + [w.dst_stub for w in wires]
        xs_all = [b.x for b in obstacles] + [b.right for b in obstacles] + [p[0] for p in stubs]
        ys_all = [b.y for b in obstacles] + [b.bottom for b in obstacles] + [p[1] for p in stubs]
        if not xs_all:
            xs_all, ys_all = [0.0], [0.0]
        x0 = (min(xs_all) - PAD) // GRID * GRID
        x1 = max(xs_all) + PAD
        if xlim is not None:
            x0 = max(x0, -(-xlim[0] // GRID) * GRID)
            x1 = min(x1, xlim[1])
        y0 = (min(ys_all) - PAD) // GRID * GRID
        y1 = max(ys_all) + PAD
        xs = {x0 + i * GRID for i in range(int((x1 - x0) // GRID) + 1)}
        ys = {y0 + i * GRID for i in range(int((y1 - y0) // GRID) + 1)}
        xs |= {float(p[0]) for p in stubs}
        ys |= {float(p[1]) for p in stubs}
        self.xs = sorted(xs)
        self.ys = sorted(ys)
        self.nx = len(self.xs)
        self.blocked = bytearray(self.nx * len(self.ys))
        for b in obstacles:
            i0 = bisect.bisect_right(self.xs, b.x)
            i1 = bisect.bisect_left(self.xs, b.right)
            j0 = bisect.bisect_right(self.ys, b.y)
            j1 = bisect.bisect_left(self.ys, b.bottom)
            for j in range(j0, j1):
                row = j * self.nx
                for i in range(i0, i1):
                    self.blocked[row + i] = 1
        # point -> {net: [uses horizontally, uses vertically]}
        self.occ: dict[int, dict[str, list[int]]] = {}
        # wire key -> the (point, mask) it occupies
        self.paths: dict[str, list[tuple[int, int]]] = {}
        # points on a pin's lead-in, where a crossing is hard to read: how much worse it
        # is there (most of all where something is written on the wire)
        self.leads: dict[int, int] = {}
        for w in wires:  # reserve every pin's stub before routing anything
            self._occupy_run(w.net, w.src[0], w.src_stub[0], w.src[1], 3)
            self._occupy_run(w.net, w.dst_stub[0], w.dst[0], w.dst[1], 10 if w.room else 3)

    # -- grid helpers --------------------------------------------------------

    def _index(self, x: float, y: float) -> int | None:
        i = bisect.bisect_left(self.xs, x)
        j = bisect.bisect_left(self.ys, y)
        if i < self.nx and j < len(self.ys) and self.xs[i] == x and self.ys[j] == y:
            return j * self.nx + i
        return None

    def _mark(self, net: str, p: int, mask: int, n: int = 1) -> None:
        d = self.occ.setdefault(p, {})
        c = d.setdefault(net, [0, 0])
        if mask & H:
            c[0] += n
        if mask & V:
            c[1] += n
        if c == [0, 0]:
            del d[net]

    def _occupy_run(self, net: str, xa: float, xb: float, y: float, lead: int = 0) -> None:
        j = bisect.bisect_left(self.ys, y)
        if j >= len(self.ys) or self.ys[j] != y:
            return
        lo, hi = min(xa, xb), max(xa, xb)
        for i in range(bisect.bisect_left(self.xs, lo), bisect.bisect_right(self.xs, hi)):
            self._mark(net, j * self.nx + i, H)
            if lead:
                self.leads[j * self.nx + i] = lead

    def occupy_polyline(self, net: str, pts: list[Point]) -> None:
        """Reserve a wire drawn by hand (axis-aligned segments only)."""
        for (xa, ya), (xb, yb) in pairwise(pts):
            if ya == yb:
                self._occupy_run(net, xa, xb, ya)
            elif xa == xb:
                i = bisect.bisect_left(self.xs, xa)
                if i >= self.nx or self.xs[i] != xa:
                    continue
                lo, hi = min(ya, yb), max(ya, yb)
                for j in range(bisect.bisect_left(self.ys, lo), bisect.bisect_right(self.ys, hi)):
                    self._mark(net, j * self.nx + i, V)

    # -- search ----------------------------------------------------------------

    def _point_costs(self, net: str, p: int) -> tuple[float, float, float]:
        """Cost of passing p horizontally, vertically, or turning there."""
        o = self.occ.get(p)
        if not o:
            return 0.0, 0.0, 0.0
        cross = self.cross * self.leads.get(p, 1)
        ch = cv = cc = 0.0
        for n, (uh, uv) in o.items():
            if n == net:
                continue
            if uh and not uv:  # other net passes horizontally
                ch += OVERLAP
                cv += cross
            elif uv and not uh:
                ch += cross
                cv += OVERLAP
            else:
                ch += OVERLAP
                cv += OVERLAP
            cc += OVERLAP
        return ch, cv, cc

    def _search(self, net: str, s: int, g: int) -> list[tuple[int, int]] | None:
        """A* over (point, direction) states, encoded as point * 4 + direction."""
        nx, ny = self.nx, len(self.ys)
        xs, ys, blocked, occ = self.xs, self.ys, self.blocked, self.occ
        bend = self.bend
        gx, gy = xs[g % nx], ys[g // nx]
        goal = -1
        best: dict[int, float] = {s * 4: 0.0}
        prev: dict[int, int] = {}
        heap: list[tuple[float, float, int, int]] = [(0.0, 0.0, 0, s * 4)]
        count = 0
        while heap:
            _f, cost, _c, st = heapq.heappop(heap)
            if st == goal:
                path: list[tuple[int, int]] = []
                cur = prev[goal]
                while True:
                    path.append((cur >> 2, cur & 3))
                    if cur == s * 4:
                        break
                    cur = prev[cur]
                return path[::-1]
            if best.get(st, INF) < cost:
                continue
            p, d = st >> 2, st & 3
            ix, iy = p % nx, p // nx
            ch, cv, cc = self._point_costs(net, p)
            straight = ch if d < 2 else cv
            if p == g and d != 1:
                fc = cost + (bend + cc if d != 0 else straight)
                if fc < best.get(goal, INF):
                    best[goal] = fc
                    prev[goal] = st
                    count += 1
                    heapq.heappush(heap, (fc, fc, count, goal))
            for nd in range(4):
                if nd == _REV[d]:
                    continue
                qx, qy = ix + _DX[nd], iy + _DY[nd]
                if qx < 0 or qx >= nx or qy < 0 or qy >= ny:
                    continue
                q = qy * nx + qx
                if blocked[q] and q != g:
                    continue
                step = (xs[qx] - xs[ix]) if nd == 0 else (xs[ix] - xs[qx]) if nd == 1 else \
                    (ys[qy] - ys[iy]) if nd == 2 else (ys[iy] - ys[qy])
                own = occ.get(q)
                if own is not None and net in own:
                    step *= 0.3  # follow the net's own trunk
                nc = cost + step + (straight if nd == d else bend + cc)
                qs = q * 4 + nd
                if nc < best.get(qs, INF):
                    best[qs] = nc
                    prev[qs] = st
                    count += 1
                    dx, dy = xs[qx] - gx, ys[qy] - gy
                    h = (dx if dx > 0 else -dx) + (dy if dy > 0 else -dy)
                    if dx and dy:
                        h += bend  # at least one more bend
                    heapq.heappush(heap, (nc + h, nc, count, qs))
        return None

    def rip_up(self, w: Wire) -> None:
        for p, mask in self.paths.pop(w.key, []):
            self._mark(w.net, p, mask, -1)

    def adopt(self, w: Wire, points: list[Point]) -> bool:
        """Take over a route from an earlier drawing, if it is still one: from pin to pin,
        clear of the shapes, and not along (or turning on) another net's wire."""
        s, g = self._index(*w.src_stub), self._index(*w.dst_stub)
        states = self._along([w.src, *points, w.dst], s, g) if s is not None and g is not None else None
        if not states:
            return False
        marks: list[tuple[int, int]] = []
        for k, (p, d) in enumerate(states):
            mask = _ORI[d] | _ORI[states[k + 1][1] if k + 1 < len(states) else 0]
            if self.blocked[p] and p not in (s, g):
                return False
            for net, (uh, uv) in self.occ.get(p, {}).items():
                if net != w.net and (mask == H | V or (uh and mask == H) or (uv and mask == V)):
                    return False
            marks.append((p, mask))
        for p, mask in marks:
            self._mark(w.net, p, mask)
        self.paths[w.key] = marks
        return True

    def _along(self, path: list[Point], s: int, g: int) -> list[tuple[int, int]] | None:
        """The grid points of a path between two of them, each with the direction that the
        path comes from. None if the path does not go that way, or not along the grid."""
        out: list[tuple[int, int]] = []
        for k, ((xa, ya), (xb, yb)) in enumerate(pairwise(path)):
            if (xa == xb) == (ya == yb):
                return None
            d = (0 if xb > xa else 1) if ya == yb else (2 if yb > ya else 3)
            if k in (0, len(path) - 2) and d != 0:
                return None  # out of the driver and into the sink from the left
            if d < 2:
                j = bisect.bisect_left(self.ys, ya)
                if j == len(self.ys) or self.ys[j] != ya:
                    return None
                a, b = bisect.bisect_left(self.xs, min(xa, xb)), bisect.bisect_right(self.xs, max(xa, xb))
                run = [j * self.nx + i for i in range(a, b)]
            else:
                i = bisect.bisect_left(self.xs, xa)
                if i == self.nx or self.xs[i] != xa:
                    return None
                a, b = bisect.bisect_left(self.ys, min(ya, yb)), bisect.bisect_right(self.ys, max(ya, yb))
                run = [j * self.nx + i for j in range(a, b)]
            out += [(p, d) for p in (run if d in (0, 2) else reversed(run)) if not out or p != out[-1][0]]
        pts = [p for p, _ in out]
        if s not in pts or g not in pts:
            return None
        return out[pts.index(s):len(pts) - pts[::-1].index(g)]

    def route(self, w: Wire) -> list[Point] | None:
        """Bend points of the wire (without its two ends), or None if no route."""
        s = self._index(*w.src_stub)
        g = self._index(*w.dst_stub)
        if s is None or g is None:
            return None
        saved = self.blocked[s], self.blocked[g]
        self.blocked[s] = self.blocked[g] = 0
        try:
            states = self._search(w.net, s, g)
        finally:
            self.blocked[s], self.blocked[g] = saved
        if states is None:
            return None
        # occupy, with the orientation(s) used at each point
        marks: list[tuple[int, int]] = []
        for k, (p, d) in enumerate(states):
            dout = states[k + 1][1] if k + 1 < len(states) else 0
            marks.append((p, _ORI[d] | _ORI[dout]))
            self._mark(w.net, p, _ORI[d] | _ORI[dout])
        self.paths[w.key] = marks
        pts: list[Point] = [w.src] + [(self.xs[p % self.nx], self.ys[p // self.nx]) for p, _ in states]
        pts.append(w.dst)
        return _corners(pts)


def _corners(pts: list[Point]) -> list[Point]:
    out: list[Point] = []
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        if b in (a, c):
            continue
        if (a[0] == b[0] == c[0]) or (a[1] == b[1] == c[1]):
            continue
        out.append((float(num(b[0])), float(num(b[1]))))
    return out


def route_all(obstacles: list[Box], wires: list[Wire],
              fixed: list[tuple[str, list[Point]]] | None = None,
              bend: float = BEND, cross: float = CROSS,
              xlim: tuple[float, float] | None = None,
              earlier: dict[str, list[Point]] | None = None) -> dict[str, list[Point]]:
    """Route wires (see module doc). `fixed`: (net, polyline) of wires drawn by hand;
    `xlim`: wires stay within these x coordinates; `earlier`: routes of an earlier
    drawing, which stay wherever they still fit."""
    r = Router(obstacles, wires, bend, cross, xlim)
    for net, pts in fixed or []:
        r.occupy_polyline(net, pts)
    order = sorted(wires, key=lambda w: (abs(w.src[0] - w.dst[0]) + abs(w.src[1] - w.dst[1]), w.key))
    old = earlier or {}
    out = {w.key: old[w.key] for w in order if w.key in old and r.adopt(w, old[w.key])}
    order = [w for w in order if w.key not in out]
    for n in range(PASSES):
        for w in order:
            if n:
                r.rip_up(w)
            pts = r.route(w)
            if pts is not None:
                out[w.key] = pts
            else:
                out.pop(w.key, None)
    return out
