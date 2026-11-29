// grtl_not: built-in part of graphical-rtl - inverter
module grtl_not #(
  parameter int W = 1
) (
  input  logic [W-1:0] a,
  output logic [W-1:0] y
);
  assign y = ~a;
endmodule
