// axis_mux2_if: axis_mux2 with axis_if ports
module axis_mux2_if #(
  parameter int DW = 24
) (
  input  logic sel,
  axis_if.slave  s0_axis,
  axis_if.slave  s1_axis,
  axis_if.master m_axis
);
  axis_mux2 #(.DW(DW)) u_mux (
    .sel            (sel),
    .s0_axis_tdata  (s0_axis.tdata),
    .s0_axis_tvalid (s0_axis.tvalid),
    .s0_axis_tready (s0_axis.tready),
    .s0_axis_tuser  (s0_axis.tuser),
    .s0_axis_tlast  (s0_axis.tlast),
    .s1_axis_tdata  (s1_axis.tdata),
    .s1_axis_tvalid (s1_axis.tvalid),
    .s1_axis_tready (s1_axis.tready),
    .s1_axis_tuser  (s1_axis.tuser),
    .s1_axis_tlast  (s1_axis.tlast),
    .m_axis_tdata   (m_axis.tdata),
    .m_axis_tvalid  (m_axis.tvalid),
    .m_axis_tready  (m_axis.tready),
    .m_axis_tuser   (m_axis.tuser),
    .m_axis_tlast   (m_axis.tlast)
  );
endmodule
