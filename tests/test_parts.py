"""Built-in parts, the parts tray next to the diagram, and names for fresh parts."""

from __future__ import annotations

import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.drawio import Cell, page_model, read_cells, read_pages
from graphical_rtl.gates import GATES, ORDER, builtin_files
from graphical_rtl.library import module_parts
from graphical_rtl.svlib import Filelist, SvLibrary
from graphical_rtl.sync import Paths, SyncError, run_check, run_generate, sync
from graphical_rtl.tray import LAYER_ID, TRAY_ID, tray_members

verilator = pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")


def _quiet(_m: str) -> None:
    pass


@pytest.fixture()
def new(tmp_path: Path) -> Paths:
    """A design with no lower modules at all; every part next to the diagram."""
    assert main(["new", str(tmp_path / "my_top"), "--no-open"]) == 0
    p = Paths.for_design(tmp_path / "my_top.yaml")
    _all_parts(p)
    return p


@pytest.fixture()
def vpipe(workdir: Path) -> Paths:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(p.yaml, workdir / "gen", _quiet)
    _all_parts(p)
    return p


def _all_parts(p: Paths) -> None:
    text = p.layout.read_text()
    assert text.count("parts: modules") == 1
    p.layout.write_text(text.replace("parts: modules", "parts: all"))
    run_generate(p.yaml, p.base / "gen", _quiet)


def _generate(p: Paths) -> list[str]:
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append)
    return log


def _cells(p: Paths) -> list[Cell]:
    return read_cells(page_model(read_pages(p.drawio.read_text())[0]))


class Draw:
    """What a person does in draw.io."""

    def __init__(self, p: Paths):
        self.p = p
        self.file = ET.fromstring(p.drawio.read_text())
        root = self.file.find("diagram/mxGraphModel/root")
        assert root is not None
        self.root = root
        self.n = 0

    def _id(self) -> str:
        self.n += 1
        return f"XyZ-{self.n}"

    def part(self, **attrs: str) -> ET.Element:
        return next(e for e in self.root if all(e.get(k) == v for k, v in attrs.items())
                    and (m := e.find("mxCell")) is not None and m.get("parent") == TRAY_ID)

    def copy(self, x: int, y: int, parent: str = "1", **attrs: str) -> str:
        """Cmd + drag a part out of the tray."""
        part = self.part(**attrs)
        ids: dict[str, str] = {}
        for e in [part, *(c for c in self.root if (m := c.find("mxCell")) is not None
                          and m.get("parent") == part.get("id"))]:
            c = ET.fromstring(ET.tostring(e))
            ids[c.get("id", "")] = self._id()
            c.set("id", ids[c.get("id", "")])
            m = c.find("mxCell")
            g = c.find("mxCell/mxGeometry")
            assert m is not None and g is not None
            if e is part:
                m.set("parent", parent)
                g.set("x", str(x))
                g.set("y", str(y))
            else:
                m.set("parent", ids[m.get("parent", "")])
            self.root.append(c)
        return ids[part.get("id", "")]

    def set(self, cid: str, **attrs: str) -> str:
        next(e for e in self.root if e.get("id") == cid).attrib.update(attrs)
        return cid

    def pin(self, block: str, port: str) -> str:
        return next(e.get("id", "") for e in self.root if e.get("port") == port
                    and (m := e.find("mxCell")) is not None and m.get("parent") == block)

    def wire(self, a: str, b: str) -> None:
        e = ET.SubElement(self.root, "mxCell", {"id": self._id(), "edge": "1", "parent": "1", "style": "",
                                                "source": a, "target": b})
        ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})

    def save(self) -> None:
        self.p.drawio.write_text(ET.tostring(self.file, encoding="unicode"))

    def delete(self, part: ET.Element) -> None:
        gone = [e for e in self.root if e is part or
                ((m := e.find("mxCell")) is not None and m.get("parent") == part.get("id"))]
        for e in gone:
            self.root.remove(e)


def _draw(p: Paths) -> None:
    """y <= (a & b) | (b & y), as drawn from the tray."""
    d = Draw(p)
    a, b, clk, rst = (d.set(d.copy(0, 100 * i, name="new_input"), name=n)
                      for i, n in enumerate(("a", "b", "clk", "rst_n")))
    y = d.set(d.copy(900, 0, name="new_output"), name="y")
    g1, g2 = d.copy(300, 0, module="grtl_and"), d.copy(300, 100, module="grtl_and")
    o, r = d.copy(500, 50, module="grtl_or"), d.copy(700, 50, module="grtl_dff_arn")
    for s, t in ((a, d.pin(g1, "a")), (b, d.pin(g1, "b")), (b, d.pin(g2, "a")), (d.pin(r, "q"), d.pin(g2, "b")),
                 (d.pin(g1, "y"), d.pin(o, "a")), (d.pin(g2, "y"), d.pin(o, "b")), (d.pin(o, "y"), d.pin(r, "d")),
                 (clk, d.pin(r, "clk")), (rst, d.pin(r, "rst_n")), (d.pin(r, "q"), y)):
        d.wire(s, t)
    d.save()


def test_draw_with_built_in_parts_only(new: Paths) -> None:
    _draw(new)
    log = _generate(new)
    assert "update: my_top.drawio: named u_and, u_and2, u_or, u_dff_arn" in log
    sv = (new.base / "gen" / "my_top.sv").read_text()
    assert "grtl_and u_and (" in sv and "grtl_and u_and2 (" in sv and "grtl_dff_arn u_dff_arn (" in sv
    fl = (new.base / "gen" / "my_top.f").read_text().splitlines()[1:]
    assert fl == ["grtl_parts/grtl_and.sv", "grtl_parts/grtl_dff_arn.sv", "grtl_parts/grtl_or.sv", "my_top.sv"]
    assert "filelist" not in new.yaml.read_text()
    run_check(new.yaml, new.base / "gen", _quiet)
    # YAML -> diagram -> YAML, with the symbols
    y = new.yaml.read_text()
    assert main(["export", str(new.yaml)]) == 0
    assert next(c for c in _cells(new) if c.attrs.get("instance") == "u_and").style["operation"] == "and"
    assert main(["import", str(new.drawio)]) == 0
    assert new.yaml.read_text() == y


@verilator
def test_built_in_parts_lint(new: Paths) -> None:
    _draw(new)
    _generate(new)
    r = subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", "my_top", "-f", "my_top.f"],
                       cwd=new.base / "gen", capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and "%Warning" not in r.stderr, r.stderr
    for name, f in builtin_files().items():
        r = subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", name, str(f)],
                           capture_output=True, text=True, timeout=300)
        assert r.returncode == 0 and "%Warning" not in r.stderr, r.stderr


@verilator
def test_built_in_parts_do_what_they_say(tmp_path: Path) -> None:
    expect = {"and": "a & b", "or": "a | b", "xor": "a ^ b", "nand": "~(a & b)", "nor": "~(a | b)",
              "xnor": "~(a ^ b)"}
    lines = ["module tb; logic [1:0] a, b; logic s; logic [1:0] y[8]; int bad = 0;"]
    for i, n in enumerate(expect):
        lines.append(f"  grtl_{n} #(.W(2)) u{i} (.a(a), .b(b), .y(y[{i}]));")
    lines += ["  grtl_not #(.W(2)) u6 (.a(a), .y(y[6]));",
              "  grtl_mux2 #(.W(2)) u7 (.d0(a), .d1(b), .sel(s), .y(y[7]));",
              "  logic clk = 0, rst_n = 0, en = 0; logic [1:0] d, q0, q1, q2;",
              "  grtl_dff #(.W(2)) r0 (.clk, .d, .q(q0)); grtl_dff_arn #(.W(2)) r1 (.clk, .rst_n, .d, .q(q1));",
              "  grtl_dff_arne #(.W(2)) r2 (.clk, .rst_n, .en, .d, .q(q2));",
              "  task tick; #1 clk = 1; #1 clk = 0; endtask",
              "  initial begin for (int k = 0; k < 32; k++) begin {s, a, b} = k[4:0]; #1;"]
    lines += [f"    if (y[{i}] !== 2'({e})) bad++;" for i, e in enumerate(expect.values())]
    lines += ["    if (y[6] !== ~a) bad++; if (y[7] !== (s ? b : a)) bad++; end",
              "    d = 2; #1; if (q1 !== 0 || q2 !== 0) bad++; rst_n = 1; tick;",
              "    if (q0 !== 2 || q1 !== 2 || q2 !== 0) bad++; en = 1; d = 3; tick;",
              "    if (q0 !== 3 || q1 !== 3 || q2 !== 3) bad++; rst_n = 0; #1;",
              "    if (q0 !== 3 || q1 !== 0 || q2 !== 0) bad++;",
              "    if (bad == 0) $display(\"PASS\"); else $display(\"FAIL\"); $finish; end", "endmodule"]
    (tmp_path / "tb.sv").write_text("\n".join(lines) + "\n")
    r = subprocess.run(["verilator", "--binary", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module",
                        "tb", *map(str, builtin_files().values()), "tb.sv", "-o", "sim"],
                       cwd=tmp_path, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr
    out = subprocess.run([str(tmp_path / "obj_dir" / "sim")], capture_output=True, text=True, timeout=60).stdout
    assert re.search(r"^PASS$", out, re.M), out


def test_every_symbol_fits_its_module() -> None:
    lib = SvLibrary(Filelist())
    assert set(ORDER) == set(builtin_files()) == set(lib.builtin) and set(GATES) <= set(ORDER)
    for name, s in GATES.items():
        assert {p for p, _ in s.rows} == {p.name for p in lib.modules[name].ports} and lib.modules[name].symbol == s
        # pins on the routing grid (10 px)
        assert all((y + 5) % 10 == 0 and 0 <= y <= s.h - 10 for _, y in s.rows)


def test_own_module_of_the_same_name_wins(tmp_path: Path) -> None:
    (tmp_path / "x.sv").write_text("module grtl_and (input logic p, output logic q); assign q = p; endmodule\n")
    (tmp_path / "x.f").write_text("x.sv\n")
    lib = SvLibrary.load(tmp_path, "x.f")
    assert "grtl_and" not in lib.builtin and [p.name for p in lib.modules["grtl_and"].ports] == ["p", "q"]
    part = next(p for p in module_parts(lib, []) if p.title == "grtl_and")
    assert "operation=and" not in ET.tostring(part.model, encoding="unicode")


# -- the tray -----------------------------------------------------------------------


def test_tray_has_generic_parts_and_the_modules(vpipe: Paths) -> None:
    cells = _cells(vpipe)
    inside = tray_members(cells)
    mods = {c.attrs["module"] for c in cells if c.id in inside and "module" in c.attrs}
    assert mods == set(ORDER) | {"tpg", "axis_mux2", "axis_reg", "axis_stats", "bright_adj", "lg_and2", "lg_reg"}
    assert all(c.attrs["instance"].endswith("?") for c in cells if c.id in inside and "instance" in c.attrs)
    box = next(c.box for c in cells if c.id == TRAY_ID)
    others = [c.box for c in cells if c.vertex and c.box is not None and c.parent == "1"]
    assert box is not None and all(box.right < o.x for o in others if o is not None)  # not in the way


def test_tray_is_not_in_the_circuit(vpipe: Paths) -> None:
    sync(vpipe, _quiet)
    assert "grtl_" not in (vpipe.base / "gen" / "vpipe_top.sv").read_text()
    assert "grtl_" not in vpipe.yaml.read_text() and "tray" not in vpipe.layout.read_text()
    assert main(["import", str(vpipe.drawio)]) == 0  # nor kept as a decoration
    assert "tray" not in vpipe.layout.read_text()


def test_tray_follows_the_file_list(vpipe: Paths) -> None:
    (vpipe.base / "lg_or3.sv").write_text("module lg_or3 (input logic a, input logic b, input logic c, "
                                          "output logic y); assign y = a | b | c; endmodule\n")
    with (vpipe.base / "vpipe.f").open("a") as f:
        f.write("\nlg_or3.sv\n")
    assert "update: vpipe_top.drawio: parts tray updated" in _generate(vpipe)
    assert Draw(vpipe).part(module="lg_or3").get("grtl") == "logic"
    assert not [m for m in _generate(vpipe) if m.startswith("update:")]  # settled


def test_tray_is_added_to_an_older_diagram(vpipe: Paths) -> None:
    d = Draw(vpipe)
    inside = tray_members(_cells(vpipe))
    for e in [e for e in d.root if e.get("id") in inside]:
        d.root.remove(e)
    d.save()
    assert "update: vpipe_top.drawio: parts tray added" in _generate(vpipe)
    assert any(c.grtl == "tray" for c in _cells(vpipe))


def test_tray_stays_where_it_was_moved(vpipe: Paths) -> None:
    d = Draw(vpipe)
    g = next(e for e in d.root if e.get("id") == TRAY_ID).find("mxCell/mxGeometry")
    assert g is not None
    g.set("x", "-3000")
    d.save()
    _generate(vpipe)
    d = Draw(vpipe)
    d.delete(d.part(module="grtl_or"))  # damaged: made again, in place
    d.save()
    assert "update: vpipe_top.drawio: parts tray updated" in _generate(vpipe)
    box = next(c.box for c in _cells(vpipe) if c.id == TRAY_ID)
    assert box is not None and box.x == -3000 and Draw(vpipe).part(module="grtl_or") is not None
    assert main(["export", str(vpipe.yaml)]) == 0  # the whole diagram is made again
    box = next(c.box for c in _cells(vpipe) if c.id == TRAY_ID)
    assert box is not None and box.x == -3000


def test_tray_can_be_turned_off(vpipe: Paths) -> None:
    vpipe.layout.write_text(vpipe.layout.read_text().replace("parts: all", "parts: none"))
    _generate(vpipe)
    cells = _cells(vpipe)
    assert not any(c.grtl == "tray" or c.id == LAYER_ID for c in cells)
    assert not [m for m in _generate(vpipe) if m.startswith("update:")]


def test_tray_has_the_modules_only_by_default(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(p.yaml, workdir / "gen", _quiet)
    cells = _cells(p)
    inside = tray_members(cells)
    assert {c.attrs["module"] for c in cells if c.id in inside and "module" in c.attrs} == {
        "tpg", "axis_mux2", "axis_reg", "axis_stats", "bright_adj", "lg_and2", "lg_reg"}
    assert not [c for c in cells if c.id in inside and c.grtl in ("port", "const", "label")]
    assert next(c for c in cells if c.id == TRAY_ID).style["deletable"] == "0"  # not by accident


def test_no_tray_without_modules(tmp_path: Path) -> None:
    assert main(["new", str(tmp_path / "t"), "--no-open"]) == 0
    assert not any(c.grtl == "tray" for c in _cells(Paths.for_design(tmp_path / "t.yaml")))


def test_bad_parts_rule(vpipe: Paths, capsys: pytest.CaptureFixture[str]) -> None:
    vpipe.drawio.write_text(vpipe.drawio.read_text().replace('rule_parts="all"', 'rule_parts="some"'))
    assert main(["generate", str(vpipe.yaml), "-o", str(vpipe.base / "gen")]) == 1
    assert "rule_parts" in capsys.readouterr().err


def test_part_dragged_out_without_copying(new: Paths) -> None:
    """It is a part of the circuit then, and the tray gets a new one."""
    d = Draw(new)
    e = d.part(module="grtl_not")
    m = e.find("mxCell")
    assert m is not None
    m.set("parent", "1")
    d.save()
    with pytest.raises(SyncError, match=r"u_not\.a: input is not connected"):
        _generate(new)
    assert Draw(new).part(module="grtl_not").get("instance") == "u_not?"
    cells = _cells(new)
    assert sum(c.attrs.get("instance") == "u_not" for c in cells) == 1
    assert len({c.id for c in cells}) == len(cells)
    d = Draw(new)  # and once more
    m = d.part(module="grtl_not").find("mxCell")
    assert m is not None
    m.set("parent", "1")
    d.save()
    with pytest.raises(SyncError, match=r"u_not2\.a: input is not connected"):
        _generate(new)
    cells = _cells(new)
    assert len({c.id for c in cells}) == len(cells)


def test_wire_to_the_tray(vpipe: Paths) -> None:
    d = Draw(vpipe)
    d.wire("port:cfg_offset", d.pin(d.part(module="bright_adj").get("id", ""), "offset"))
    d.save()
    with pytest.raises(SyncError, match="attached to a part in the parts tray: copy the part out first"):
        _generate(vpipe)


def test_drawn_on_the_parts_layer(new: Paths) -> None:
    """Parts dropped while the tray's layer was the active one count all the same."""
    d = Draw(new)
    a = d.set(d.copy(0, 0, parent=LAYER_ID, name="new_input"), name="a")
    y = d.set(d.copy(500, 0, name="new_output"), name="y")
    g = d.copy(200, 0, parent=LAYER_ID, module="grtl_not")
    d.wire(a, d.pin(g, "a"))
    d.wire(d.pin(g, "y"), y)
    note = ET.SubElement(d.root, "mxCell", {"id": "note", "value": "hi", "style": "text;", "vertex": "1",
                                            "parent": LAYER_ID})
    ET.SubElement(note, "mxGeometry", {"x": "9", "y": "9", "width": "40", "height": "20", "as": "geometry"})
    d.save()
    _generate(new)
    assert "a: a" in new.yaml.read_text() and 'parent="1"' in new.layout.read_text()
    assert main(["export", str(new.yaml)]) == 0
    assert 'id="note"' in new.drawio.read_text()


def test_names_avoid_what_is_there(vpipe: Paths) -> None:
    d = Draw(vpipe)
    b = d.copy(0, 2000, module="lg_and2")
    d.set(d.copy(0, 2200, module="tpg"))  # u_tpg is taken
    d.save()
    with pytest.raises(SyncError) as ei:
        _generate(vpipe)
    assert "u_lg_and2.a: input is not connected" in str(ei.value) and "u_tpg2.clk" in str(ei.value)
    assert any(c.id == b and c.attrs["instance"] == "u_lg_and2" for c in _cells(vpipe))


def test_open_does_not_name_parts(new: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(_d: Path) -> bool:
        return True

    monkeypatch.setattr("graphical_rtl.cli.open_diagram", fake)
    d = Draw(new)
    b = d.copy(0, 0, module="grtl_and")
    d.save()
    before = new.drawio.read_text()
    assert main(["open", str(new.yaml)]) == 0
    assert new.drawio.read_text() == before
    assert any(c.id == b and c.attrs["instance"] == "u_and?" for c in _cells(new))


def test_review_diagram_has_no_tray(vpipe: Paths) -> None:
    assert main(["diff", str(vpipe.yaml), "--base", str(vpipe.yaml), "-o", str(vpipe.base / "gen")]) == 0
    assert 'grtl="tray"' not in (vpipe.base / "gen" / "vpipe_top.diff.drawio").read_text()
