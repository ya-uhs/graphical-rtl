// bright_adj_if: bright_adj with axis_if ports
module bright_adj_if #(
  parameter int DW = 24
) (
  input  logic clk,
  input  logic rst_n,
  input  logic signed [8:0] offset,
  axis_if.slave  s_axis,
  axis_if.master m_axis
);
  bright_adj u_core (
    .clk           (clk),
    .rst_n         (rst_n),
    .offset        (offset),
    .s_axis_tdata  (s_axis.tdata),
    .s_axis_tvalid (s_axis.tvalid),
    .s_axis_tready (s_axis.tready),
    .s_axis_tuser  (s_axis.tuser),
    .s_axis_tlast  (s_axis.tlast),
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
