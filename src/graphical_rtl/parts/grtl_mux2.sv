// grtl_mux2: built-in part of graphical-rtl - 2:1 multiplexer (sel = 1 selects d1)
module grtl_mux2 #(
  parameter int W = 1
) (
  input  logic [W-1:0] d0,
  input  logic [W-1:0] d1,
  input  logic         sel,
  output logic [W-1:0] y
);
  assign y = sel ? d1 : d0;
endmodule
