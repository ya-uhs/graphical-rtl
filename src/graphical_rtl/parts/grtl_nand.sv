// grtl_nand: built-in part of graphical-rtl - 2-input NAND
module grtl_nand #(
  parameter int W = 1
) (
  input  logic [W-1:0] a,
  input  logic [W-1:0] b,
  output logic [W-1:0] y
);
  assign y = ~(a & b);
endmodule
