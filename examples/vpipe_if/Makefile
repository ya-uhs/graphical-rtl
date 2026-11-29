# vpipe_if: Verilator flows for the generated vpipe_core (axis_if version).
# The testbench is the vpipe one; rtl/shell/vpipe_top.sv adapts its signal ports
# to the interface ports of the generated core.
#   make lint TOP_SV=<generated vpipe_core.sv>
#   make sim  TOP_SV=<generated vpipe_core.sv>
TOP_SV  ?= ../../gen/vpipe_core.sv
BUILD   ?= build
VFLAGS   = -Wall -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL

lint:
	verilator --lint-only $(VFLAGS) --top-module vpipe_core -f vpipe_if.f $(TOP_SV)

sim:
	mkdir -p $(BUILD)
	verilator --binary -j 0 --timing -Wno-fatal -Wno-lint -Wno-style \
	  --top-module tb_vpipe -f vpipe_if.f $(TOP_SV) rtl/shell/vpipe_top.sv ../vpipe/tb/tb_vpipe.sv \
	  --Mdir $(BUILD) -o sim
	$(BUILD)/sim | tee $(BUILD)/sim.log
	@grep -q '^PASS$$' $(BUILD)/sim.log  # the testbench always ends with $$finish

clean:
	rm -rf build

.PHONY: lint sim clean
