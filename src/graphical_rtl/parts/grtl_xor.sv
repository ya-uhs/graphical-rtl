// grtl_xor: built-in part of graphical-rtl - 2-input XOR
module grtl_xor #(
  parameter int W = 1
) (
  input  logic [W-1:0] a,
  input  logic [W-1:0] b,
  output logic [W-1:0] y
);
  assign y = a ^ b;
endmodule
