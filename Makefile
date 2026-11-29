# graphical-rtl
#   make generate   sync <top>.yaml <-> <top>.drawio (whichever changed), write gen/<top>.sv, check it
#   make lint       Verilator lint of the generated top (via the design's own Makefile)
#   make sim        run the design's testbench on the generated top
#   make watch      generate + lint whenever the diagram or the YAML is saved
#   make tidy       generate, then rebuild the diagram from the YAML (re-route wires; reopen it in draw.io)
#   make relayout   like tidy, but also place every shape again by the layout rules
#   make diff       changes since REV (default HEAD): list + gen/<top>.diff.drawio/.png for review
#   make check      for CI: YAML valid, diagram/library in step, SV compiles, Verilator lint
#   make library    draw.io shape library from the SV modules (<top>.lib.xml)
#   make test / typecheck
DESIGN ?= examples/vpipe/vpipe_top.yaml
GEN    ?= gen
GRTL   ?= uv run grtl
REV    ?= HEAD

TOP    := $(patsubst %.yaml,%,$(notdir $(DESIGN)))
DIR    := $(patsubst %/,%,$(dir $(DESIGN)))
GEN_SV := $(abspath $(GEN)/$(TOP).sv)
WATCH  := $(DESIGN) $(DIR)/$(TOP).layout.yaml $(DIR)/$(TOP).drawio

generate:
	$(GRTL) generate $(DESIGN) -o $(GEN)

lint:
	$(MAKE) -C $(DIR) lint TOP_SV=$(GEN_SV)

sim:
	$(MAKE) -C $(DIR) sim TOP_SV=$(GEN_SV)

library:
	$(GRTL) library $(DESIGN)

tidy: generate
	$(GRTL) export $(DESIGN)

relayout: generate
	$(GRTL) export --relayout $(DESIGN)

diff:
	$(GRTL) diff $(DESIGN) --rev $(REV) -o $(GEN) --png

check:
	$(GRTL) check $(DESIGN) -o $(GEN)
	$(MAKE) --no-print-directory lint

watch:
	@if command -v entr >/dev/null 2>&1; then \
	  while true; do ls $(WATCH) 2>/dev/null | entr -d -n sh -c '$(MAKE) --no-print-directory generate lint'; done; \
	elif command -v inotifywait >/dev/null 2>&1; then \
	  while true; do $(MAKE) --no-print-directory generate lint; \
	    inotifywait -qq -e close_write -e moved_to $(DIR); done; \
	else \
	  echo "(entr/inotifywait not found: polling)"; \
	  $(GRTL) watch $(DESIGN) -o $(GEN) --then '$(MAKE) --no-print-directory lint'; \
	fi

test:
	uv run pytest -q

typecheck:
	uv run pyright

clean:
	rm -rf $(GEN)
	$(MAKE) -C $(DIR) clean

.PHONY: generate lint sim library tidy relayout diff check watch test typecheck clean
