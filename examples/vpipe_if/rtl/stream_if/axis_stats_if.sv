// axis_stats_if: axis_stats with axis_if ports
module axis_stats_if #(
  parameter int DW       = 24,
  parameter int V_ACTIVE = 8
) (
  input  logic            clk,
  input  logic            rst_n,
  axis_if.slave           s_axis,
  axis_if.master          m_axis,
  output vid_pkg::stats_t stats
);
  axis_stats #(.DW(DW), .V_ACTIVE(V_ACTIVE)) u_stats (
    .clk           (clk),
    .rst_n         (rst_n),
    .s_axis_tdata  (s_axis.tdata),
    .s_axis_tvalid (s_axis.tvalid),
    .s_axis_tready (s_axis.tready),
    .s_axis_tuser  (s_axis.tuser),
    .s_axis_tlast  (s_axis.tlast),
    .m_axis_tdata  (m_axis.tdata),
    .m_axis_tvalid (m_axis.tvalid),
    .m_axis_tready (m_axis.tready),
    .m_axis_tuser  (m_axis.tuser),
    .m_axis_tlast  (m_axis.tlast),
    .stats         (stats)
  );
endmodule
