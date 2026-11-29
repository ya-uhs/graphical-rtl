// axis_if: AXI4-Stream style interface (valid/ready, SOF on tuser, EOL on tlast)
interface axis_if #(
  parameter int DW = 24
) ();
  logic [DW-1:0] tdata;
  logic          tvalid;
  logic          tready;
  logic          tuser;
  logic          tlast;

  modport master (output tdata, tvalid, tuser, tlast, input  tready);
  modport slave  (input  tdata, tvalid, tuser, tlast, output tready);
endinterface
