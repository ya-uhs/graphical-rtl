"""The built-in parts."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from graphical_rtl.gates import builtin_files
from graphical_rtl.svlib import SvLibrary

verilator = pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")


@verilator
@pytest.mark.parametrize(("name", "file"), builtin_files().items())
def test_built_in_parts_lint(name: str, file: Path) -> None:
    r = subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", name, str(file)],
                       check=False, capture_output=True, text=True, timeout=300)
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
                       cwd=tmp_path, check=False, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr
    out = subprocess.run([str(tmp_path / "obj_dir" / "sim")], check=False, capture_output=True, text=True, timeout=60).stdout
    assert re.search(r"^PASS$", out, re.MULTILINE), out


def test_own_module_of_the_same_name_wins(tmp_path: Path) -> None:
    (tmp_path / "x.sv").write_text("module grtl_and (input logic p, output logic q); assign q = p; endmodule\n")
    (tmp_path / "x.f").write_text("x.sv\n")
    lib = SvLibrary.load(tmp_path, "x.f")
    assert "grtl_and" not in lib.builtin and [p.name for p in lib.modules["grtl_and"].ports] == ["p", "q"]
