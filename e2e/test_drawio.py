"""What a person does in draw.io, done in the real draw.io, then `grtl generate`."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.schema import sink_of
from graphical_rtl.yamlio import load_design

from .app import CTRL
from .conftest import Open

RTL = """module src #(parameter int W = 8) (input logic clk, input logic en, output logic [W-1:0] q, output logic v);
  assign q = '0; assign v = en & clk; endmodule
module flt #(parameter int W = 8) (input logic clk, input logic [W-1:0] d, input logic v, output logic [W-1:0] q);
  assign q = d & {W{v & clk}}; endmodule
"""
YAML = """# kept comment
top: t
filelist: t.f
ports:
  clk: {dir: input}
  en: {dir: input}
  y: {dir: output, from: u_flt.q}
nodes:
  u_src:
    kind: block
    module: src
    connect: {clk: clk, en: en}
  u_flt:  # the filter
    kind: block
    module: flt
    connect: {clk: clk, d: u_src.q, v: u_src.v}
"""


@pytest.fixture()
def y(tmp_path: Path) -> Path:
    """A design with nothing in it yet."""
    assert main(["new", str(tmp_path / "t.yaml"), "--no-open"]) == 0
    return tmp_path / "t.yaml"


@pytest.fixture()
def old(tmp_path: Path) -> Path:
    """A design with two blocks and its diagram."""
    for name, text in {"t.sv": RTL, "t.f": "t.sv\n", "t.yaml": YAML}.items():
        (tmp_path / name).write_text(text)
    assert gen(tmp_path / "t.yaml") == 0
    return tmp_path / "t.yaml"


def gen(y: Path) -> int:
    return main(["generate", str(y), "-o", str(y.parent / "gen")])


def wires(y: Path) -> dict[str, str]:
    d = load_design(y)
    out = {sink_of(i, port): s for i, n in d.nodes.items() for port, s in n.connect.items()}
    return out | {name: p.from_ for name, p in d.ports.items() if p.from_}


def sv(y: Path) -> str:
    text = (y.parent / "gen" / f"{y.stem}.sv").read_text()
    return " ".join(text[text.index("module "):].split())


def test_draw(drawio: Open, y: Path) -> None:
    with drawio(y.with_suffix(".drawio")) as app:
        app.put("input port", 500, 250, "a")
        app.put("input port", 500, 500, "b")
        app.put("input port", 500, 800, "clk")
        app.put("grtl_and", 800, 250)
        app.put("grtl_dff", 1100, 250)
        app.put("grtl_dff", 1100, 850)  # one too many: a part can be deleted with the key
        app.delete(app.find("u_dff?").at(0.5, 0.9))
        app.write(app.find("u_dff?").at(0.5, 0.9), "typed")  # but not typed on
        assert "%instance%" in app.find("u_dff?").attrs["label"]
        app.put("net label", 950, 400, "clk")
        app.put("output port", 1400, 250, "q")
        app.put("constant", 700, 600, "1'b1")
        app.put("grtl_xor", 900, 600)
        app.put("output port", 1300, 600, "x")
        for a, b in [("a", "u_and?.a"), ("b", "u_and?.b"), ("u_and?.y", "u_dff?.d"), ("clk", "u_dff?.clk"),
                     ("u_dff?.q", "q"), ("1'b1", "u_xor?.a"), ("b", "u_xor?.b"), ("u_xor?.y", "x")]:
            app.wire(a, b)
        app.save()
    assert gen(y) == 0
    assert wires(y) == {"u_and.a": "a", "u_and.b": "b", "u_dff.d": "u_and.y", "u_dff.clk": "clk", "q": "u_dff.q",
                        "u_xor.a": "1'b1", "u_xor.b": "b", "x": "u_xor.y"}


def test_branch(drawio: Open, y: Path) -> None:
    with drawio(y.with_suffix(".drawio")) as app:
        app.put("input port", 500, 500, "a")
        app.put("junction", 800, 500)
        app.put("grtl_not", 1000, 250)
        app.put("output port", 1300, 250, "n")
        app.put("output port", 1300, 600, "y")
        j = next(c for c in app.cells() if "waypoint" in c.style and not c.in_tray).at()
        app.drag(app.find("a").at(1), j)
        for end in (app.find("u_not?.a").at(0.1), app.find("y").at(0.1)):
            app.blank()
            app.move(j)
            time.sleep(0.7)
            app.drag((j[0] + 30, j[1]), end)  # the blue arrow that shows up on its right
        app.wire("u_not?.y", "n")
        app.save()
    assert gen(y) == 0
    assert wires(y) == {"u_not.a": "a", "n": "u_not.y", "y": "a"}


def test_inverted_wire(drawio: Open, y: Path) -> None:
    with drawio(y.with_suffix(".drawio")) as app:
        app.put("input port", 500, 300, "a")
        app.put("grtl_not", 1100, 300)
        app.put("output port", 1300, 300, "y")
        app.wire("u_not?.y", "y")
        app.put("inverted wire", 800, 700)
        line = next(c for c in app.cells() if c.edge and not c.in_tray and not c.source)
        assert line.points
        (ax, ay), (bx, by) = line.points[0], line.points[-1]
        app.click(((ax + bx) / 2, (ay + by) / 2))
        app.drag((ax, ay), app.find("a").at(1))
        app.drag((bx, by), app.find("u_not?.a").at(0.1))
        app.save()
    assert gen(y) == 0
    assert wires(y) == {"u_not.a": "~a", "y": "u_not.y"}


def test_parts_of_signals(drawio: Open, y: Path) -> None:
    with drawio(y.with_suffix(".drawio")) as app:
        app.put("input port", 500, 250, "a")
        app.put("input port", 500, 600, "c")
        app.set_data("a", type="logic [7:0]")
        app.set_data("c", type="logic [5:0]")
        app.put("concat", 900, 250)
        app.put("input of a concat", *app.find("u_cat?").at(0.2, 0.35))  # between the two it has
        app.put("output port", 1200, 250, "w")
        app.put("output port", 1200, 600, "hi")
        for src, dst in [("a", "u_cat?.input0"), ("c", "u_cat?.input1"), ("c", "u_cat?.input2"), ("u_cat?.output0", "w"),
                         ("c", "hi")]:
            app.wire(src, dst)
        app.write_on_wire("u_cat?.input2", "[3:0]")
        app.write_on_wire("hi", "[5]")
        app.write(app.find("u_cat?").at(0.6, 0.3), "u_word")
        app.save()
    assert gen(y) == 0
    assert "assign w = {a, c, c[3:0]};" in sv(y) and "output logic [17:0] w" in sv(y) and "assign hi = c[5];" in sv(y)
    y.write_text(y.read_text(encoding="utf-8").replace("c[5]", "c[4]"), encoding="utf-8")  # and on with the YAML
    assert gen(y) == 0
    assert "assign hi = c[4];" in sv(y)


def test_stub(drawio: Open, y: Path) -> None:
    with drawio(y.with_suffix(".drawio")) as app:
        app.put("input port", 500, 250, "x")
        app.put("output port", 1300, 250, "z")
        app.put("stub", 850, 250)
        box = app.find("stub")
        app.write((box.at()[0], box.at(0, 0)[1] + 14), "my_filter")
        app.put("input pin of a stub", *app.find("stub").at(0.1, 0.95))
        app.put("input port", 500, 600, "clk")
        for old_name, new in [("in", "din[7:0]"), ("out", "dout[15:0]"), ("new_input[7:0]", "clk")]:
            app.write(next(c for c in app.find("stub").pins if c.attrs.get("port") == old_name).at(), new)
        for a, b in [("x", "stub.din[7:0]"), ("clk", "stub.clk"), ("stub.dout[15:0]", "z")]:
            app.wire(a, b)
        app.save()
    assert gen(y) == 0
    assert wires(y) == {"u_my_filter.din": "x", "u_my_filter.clk": "clk", "z": "u_my_filter.dout"}
    assert "output logic [15:0] z" in sv(y) and (y.parent / "gen/grtl_stubs/my_filter.sv").exists()


def test_edit(drawio: Open, old: Path) -> None:
    with drawio(old.with_suffix(".drawio")) as app:
        app.fit()
        app.write(app.find("en").at(), "enable")
        app.delete(app.middle_of_wire("u_flt.v"))
        app.put("input port", *app.find("u_flt").at(0, 2.5), "vin")
        app.wire("vin", "u_flt.v")
        x, y0 = app.find("u_src?", tray=True).at(0.5, 0.95)
        app.drag((x, y0), (app.find("u_flt").at(0.5)[0], app.find("u_flt").at(0.5, 4)[1]), CTRL)
        app.set_data("u_src?", unused="q")
        app.set_data("u_src", unused="v")  # its wire was deleted
        app.wire("clk", "u_src?.clk")
        app.wire("enable", "u_src?.en")
        app.put("output port", *app.find("u_src?").at(1.5, 1.5), "v2")
        app.wire("u_src?.v", "v2")
        app.shift("u_flt", 0, 60)
        app.save()
    assert gen(old) == 0
    assert wires(old) == {"u_src.clk": "clk", "u_src.en": "enable", "u_flt.clk": "clk", "u_flt.d": "u_src.q", "u_flt.v": "vin",
                          "u_src2.clk": "clk", "u_src2.en": "enable", "v2": "u_src2.v", "y": "u_flt.q"}
    assert "# kept comment" in old.read_text(encoding="utf-8") and "# the filter" in old.read_text(encoding="utf-8")
    assert gen(old) == 0  # settled: the diagram that grtl wrote reads back the same


def test_wires_stay_when_the_yaml_changes(drawio: Open, old: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with drawio(old.with_suffix(".drawio")) as app:
        app.fit()
        around = app.path("u_flt.clk", "u_flt")  # round u_src
        app.shift("u_src", 0, 200)
        app.save()
        assert gen(old) == 0
        time.sleep(6)  # draw.io does not see what others write within 5 s of saving
        old.write_text(old.read_text(encoding="utf-8").replace("en: en", "en: ~en"), encoding="utf-8")
        assert gen(old) == 0
        app.reload()
        assert app.path("u_flt.clk", "u_flt") == around  # although there is nothing in the way any more
        x, y0 = app.middle_of_wire("u_flt.d", vertical=True)
        app.click((x, y0))
        app.drag((x, y0), (x + 40, y0))
        bent = app.path("u_flt.d", "u_flt")
        app.save()
        assert main(["generate", "--tidy", str(old), "-o", str(old.parent / "gen")]) == 0
        assert "reopen it" in capsys.readouterr().out  # draw.io did not see that
    with drawio(old.with_suffix(".drawio")) as app:
        app.fit()
        assert app.path("u_flt.clk", "u_flt") != around
        assert app.path("u_flt.d", "u_flt") == bent  # by hand
    assert gen(old) == 0
    assert wires(old)["u_src.en"] == "~en"


def test_an_old_diagram_is_not_taken(drawio: Open, old: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with drawio(old.with_suffix(".drawio")) as app:
        app.fit()
        old.write_text(old.read_text(encoding="utf-8").replace("en: en", "en: ~en"), encoding="utf-8")
        assert gen(old) == 0
        app.shift("u_flt", 0, 40)
        app.save()
        overwrite = app.text("^(上書き|Overwrite)$")
        assert overwrite is not None
        app.click(overwrite)
        time.sleep(2)
    assert gen(old) == 1 and "older copy" in capsys.readouterr().err
    assert wires(old)["u_src.en"] == "~en"


def test_widths_from_a_parameter(drawio: Open, old: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old.write_text(old.read_text(encoding="utf-8").replace("ports:", "parameters: {N: 4}\nports:", 1), encoding="utf-8")
    assert gen(old) == 0
    with drawio(old.with_suffix(".drawio")) as app:
        app.fit()
        app.set_data("u_src", param_W="N*2")
        app.save()
        assert gen(old) == 1  # 8 bits into 8 bits, but only as long as N is 4
        assert "u_flt.d" in capsys.readouterr().err
        app.set_data("u_flt", param_W="N*2")
        app.save()
    assert gen(old) == 0
    assert "output logic [(N*2)-1:0] y" in sv(old) and "flt #(.W(N*2)) u_flt" in sv(old)


def test_symbols(drawio: Open, old: Path) -> None:
    assert main(["symbols", str(old), "flt", "--no-open"]) == 0
    with drawio(old.parent / "symbols.drawio") as app:
        app.fit()
        flt = next(c for c in app.cells() if c.attrs.get("module") == "flt" and c.box)
        app.click(flt.at(0.5, 0.95))
        app.drag(flt.at(1, 1), flt.at(1, 2))
        app.save()
    assert gen(old) == 0
    with drawio(old.with_suffix(".drawio")) as app:
        a, b = app.find("u_src").box, app.find("u_flt").box
        assert a and b and b[3] > 1.5 * a[3]


def test_the_ports_of_a_module_change(drawio: Open, old: Path) -> None:
    sv_file = old.parent / "t.sv"
    sv_file.write_text(sv_file.read_text().replace("input logic v,", "input logic vld, input logic mode,").replace("v & clk}}", "vld & clk}}"))
    assert gen(old) == 1
    with drawio(old.with_suffix(".drawio")) as app:
        app.fit()
        app.wire("en", "u_flt.mode")
        app.save()
        assert gen(old) == 1  # the wire of the pin that is gone is still there
        app.delete(app.middle_of_wire("u_flt.v"))
        app.wire("u_src.v", "u_flt.vld")
        app.save()
    assert gen(old) == 0
    assert wires(old)["u_flt.mode"] == "en" and wires(old)["u_flt.vld"] == "u_src.v" and "u_flt.v" not in wires(old)


def test_interface(drawio: Open, tmp_path: Path) -> None:
    shutil.copytree(Path(__file__).parents[1] / "examples", tmp_path / "examples")
    y = tmp_path / "examples/vpipe_if/vpipe_core.yaml"
    assert gen(y) == 0
    before, wired = sv(y), wires(y)
    with drawio(y.with_suffix(".drawio")) as app:
        app.fit()
        app.delete(app.middle_of_wire("u_bright.s_axis"))
        app.save()
        assert gen(y) == 1
        app.wire(wired["u_bright.s_axis"], "u_bright.s_axis")
        app.save()
    assert gen(y) == 0
    assert (sv(y), wires(y)) == (before, wired)
