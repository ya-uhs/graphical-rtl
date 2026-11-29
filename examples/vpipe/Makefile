# vpipe: Verilator flows
#   make lint                      lint the golden top
#   make sim                       simulate the golden top
#   make sim TOP_SV=<path/to.sv>   simulate another top (e.g. a generated one)
#   make lint TOP_SV=<path/to.sv>  lint another top
TOP_SV ?= rtl/golden/vpipe_top.sv
NAME   ?= $(if $(findstring golden,$(TOP_SV)),golden,gen)
VFLAGS  = -Wall -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL

lint:
	verilator --lint-only $(VFLAGS) --top-module vpipe_top -f vpipe.f $(TOP_SV)

sim:
	mkdir -p build/$(NAME)
	verilator --binary -j 0 --timing -Wno-fatal -Wno-lint -Wno-style \
	  --top-module tb_vpipe -f vpipe.f $(TOP_SV) tb/tb_vpipe.sv \
	  --Mdir build/$(NAME) -o sim
	./build/$(NAME)/sim | tee build/$(NAME)/sim.log
	@grep -q '^PASS$$' build/$(NAME)/sim.log  # the testbench always ends with $$finish

clean:
	rm -rf build

.PHONY: lint sim clean
