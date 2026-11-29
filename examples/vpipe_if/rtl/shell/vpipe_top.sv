// vpipe_top (hand-written shell): signal-level ports, as the testbench and an
// FPGA top expect, around the generated vpipe_core (which uses axis_if ports).
module vpipe_top #(
  parameter int H_ACTIVE = 16,
  parameter int V_ACTIVE = 8
) (
  input  logic              clk,
  input  logic              rst_n,
  input  logic              cfg_tpg_en,
  input  logic              cfg_use_tpg,
  input  logic [1:0]        cfg_pattern,
  input  logic signed [8:0] cfg_offset,
  input  logic [23:0]       s_axis_tdata,
  input  logic              s_axis_tvalid,
  output logic              s_axis_tready,
  input  logic              s_axis_tuser,
  input  logic              s_axis_tlast,
  output logic [23:0]       m_axis_tdata,
  output logic              m_axis_tvalid,
  input  logic              m_axis_tready,
  output logic              m_axis_tuser,
  output logic              m_axis_tlast,
  output vid_pkg::stats_t   stats
);
  axis_if #(.DW(24)) s_if ();
  axis_if #(.DW(24)) m_if ();

  assign s_if.tdata     = s_axis_tdata;
  assign s_if.tvalid    = s_axis_tvalid;
  assign s_if.tuser     = s_axis_tuser;
  assign s_if.tlast     = s_axis_tlast;
  assign s_axis_tready  = s_if.tready;

  assign m_axis_tdata   = m_if.tdata;
  assign m_axis_tvalid  = m_if.tvalid;
  assign m_axis_tuser   = m_if.tuser;
  assign m_axis_tlast   = m_if.tlast;
  assign m_if.tready    = m_axis_tready;

  vpipe_core #(.H_ACTIVE(H_ACTIVE), .V_ACTIVE(V_ACTIVE)) u_core (
    .clk         (clk),
    .rst_n       (rst_n),
    .cfg_tpg_en  (cfg_tpg_en),
    .cfg_use_tpg (cfg_use_tpg),
    .cfg_pattern (cfg_pattern),
    .cfg_offset  (cfg_offset),
    .s_axis      (s_if),
    .m_axis      (m_if),
    .stats       (stats)
  );
endmodule
