// tpg_if: tpg with an axis_if master port
module tpg_if #(
  parameter int H_ACTIVE = 16,
  parameter int V_ACTIVE = 8,
  parameter int DW       = 24
) (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       enable,
  input  logic [1:0] pattern_sel,
  axis_if.master     m_axis
);
  tpg #(.H_ACTIVE(H_ACTIVE), .V_ACTIVE(V_ACTIVE)) u_tpg (
    .clk           (clk),
    .rst_n         (rst_n),
    .enable        (enable),
    .pattern_sel   (pattern_sel),
    .m_axis_tdata  (m_axis.tdata),
    .m_axis_tvalid (m_axis.tvalid),
    .m_axis_tready (m_axis.tready),
    .m_axis_tuser  (m_axis.tuser),
    .m_axis_tlast  (m_axis.tlast)
  );

  // The core is fixed at 24 bits (RGB888): the interface must match.
  if (DW != 24) begin : g_dw_check
    $error("%m: DW must be 24");
  end
endmodule
