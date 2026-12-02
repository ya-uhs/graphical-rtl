# graphical-rtl
#   make generate   sync <top>.yaml <-> <top>.drawio (whichever changed), write gen/<top>.sv, check it
#   make lint       Verilator lint of the generated top (via the design's own Makefile)
#   make sim        run the design's testbench on the generated top
#   make tidy       generate, then rebuild the diagram from the YAML (re-route wires; reopen it in draw.io)
#   make relayout   like tidy, but also place every shape again by the layout rules
#   make diff       changes since REV (default HEAD): list + gen/<top>.diff.drawio/.png for review
#   make check      for CI: YAML valid, diagram in step, SV compiles, Verilator lint
#   make test / typecheck / ruff   the logic, types and ruff check (what CI runs)
#   make e2e                draw.io operated with mouse and keyboard, in a profile of its own (about 6 minutes)
DESIGN ?= examples/vpipe/vpipe_top.yaml
GEN    ?= gen
GRTL   ?= uv run grtl
REV    ?= HEAD

TOP    := $(patsubst %.yaml,%,$(notdir $(DESIGN)))
DIR    := $(patsubst %/,%,$(dir $(DESIGN)))
GEN_SV := $(abspath $(GEN)/$(TOP).sv)

generate:
	$(GRTL) generate $(DESIGN) -o $(GEN)

lint:
	$(MAKE) -C $(DIR) lint TOP_SV=$(GEN_SV)

sim:
	$(MAKE) -C $(DIR) sim TOP_SV=$(GEN_SV)

tidy: generate
	$(GRTL) export $(DESIGN)

relayout: generate
	$(GRTL) export --relayout $(DESIGN)

diff:
	$(GRTL) diff $(DESIGN) --rev $(REV) -o $(GEN) --png

check:
	$(GRTL) check $(DESIGN) -o $(GEN)
	$(MAKE) --no-print-directory lint

test:
	uv run pytest -q

e2e:
	uv run pytest e2e -q

typecheck:
	uv run pyright

ruff:
	uv run ruff check

clean:
	rm -rf $(GEN)
	$(MAKE) -C $(DIR) clean

.PHONY: generate lint sim tidy relayout diff check test e2e typecheck ruff clean
