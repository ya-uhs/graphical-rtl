// vpipe_top (golden, hand-written): reference for the Topwrap-generated top.
//
//   s_axis ─────────────┐
//                       ├─ u_mux ─ u_bright ─ u_oreg ─ u_stats ─ m_axis
//   u_tpg ──────────────┘    ▲                           └─ stats
//                            │ sel
//   cfg_use_tpg ─┐           │
//                ├ u_sel_and ─ u_sel_reg
//   cfg_tpg_en ──┘
module vpipe_top #(
  parameter int H_ACTIVE = 16,
  parameter int V_ACTIVE = 8
) (
  input  logic              clk,
  input  logic              rst_n,
  // config
  input  logic              cfg_tpg_en,
  input  logic              cfg_use_tpg,
  input  logic [1:0]        cfg_pattern,
  input  logic signed [8:0] cfg_offset,
  // external video in
  input  logic [23:0]       s_axis_tdata,
  input  logic              s_axis_tvalid,
  output logic              s_axis_tready,
  input  logic              s_axis_tuser,
  input  logic              s_axis_tlast,
  // video out
  output logic [23:0]       m_axis_tdata,
  output logic              m_axis_tvalid,
  input  logic              m_axis_tready,
  output logic              m_axis_tuser,
  output logic              m_axis_tlast,
  // status
  output vid_pkg::stats_t   stats
);
  logic        sel_comb, sel;

  logic [23:0] tpg_tdata;
  logic        tpg_tvalid, tpg_tready, tpg_tuser, tpg_tlast;
  logic [23:0] mux_tdata;
  logic        mux_tvalid, mux_tready, mux_tuser, mux_tlast;
  logic [23:0] brt_tdata;
  logic        brt_tvalid, brt_tready, brt_tuser, brt_tlast;
  logic [23:0] reg_tdata;
  logic        reg_tvalid, reg_tready, reg_tuser, reg_tlast;

  // --- source select (logic nodes) ---
  lg_and2 #(.W(1)) u_sel_and (.a(cfg_use_tpg), .b(cfg_tpg_en), .y(sel_comb));
  lg_reg  #(.W(1)) u_sel_reg (.clk(clk), .rst_n(rst_n), .d(sel_comb), .q(sel));

  // --- pattern generator ---
  tpg #(.H_ACTIVE(H_ACTIVE), .V_ACTIVE(V_ACTIVE)) u_tpg (
    .clk           (clk),
    .rst_n         (rst_n),
    .enable        (cfg_tpg_en),
    .pattern_sel   (cfg_pattern),
    .m_axis_tdata  (tpg_tdata),
    .m_axis_tvalid (tpg_tvalid),
    .m_axis_tready (tpg_tready),
    .m_axis_tuser  (tpg_tuser),
    .m_axis_tlast  (tpg_tlast)
  );

  // --- input select ---
  axis_mux2 #(.DW(24)) u_mux (
    .sel            (sel),
    .s0_axis_tdata  (s_axis_tdata),
    .s0_axis_tvalid (s_axis_tvalid),
    .s0_axis_tready (s_axis_tready),
    .s0_axis_tuser  (s_axis_tuser),
    .s0_axis_tlast  (s_axis_tlast),
    .s1_axis_tdata  (tpg_tdata),
    .s1_axis_tvalid (tpg_tvalid),
    .s1_axis_tready (tpg_tready),
    .s1_axis_tuser  (tpg_tuser),
    .s1_axis_tlast  (tpg_tlast),
    .m_axis_tdata   (mux_tdata),
    .m_axis_tvalid  (mux_tvalid),
    .m_axis_tready  (mux_tready),
    .m_axis_tuser   (mux_tuser),
    .m_axis_tlast   (mux_tlast)
  );

  // --- processing ---
  bright_adj u_bright (
    .clk           (clk),
    .rst_n         (rst_n),
    .offset        (cfg_offset),
    .s_axis_tdata  (mux_tdata),
    .s_axis_tvalid (mux_tvalid),
    .s_axis_tready (mux_tready),
    .s_axis_tuser  (mux_tuser),
    .s_axis_tlast  (mux_tlast),
    .m_axis_tdata  (brt_tdata),
    .m_axis_tvalid (brt_tvalid),
    .m_axis_tready (brt_tready),
    .m_axis_tuser  (brt_tuser),
    .m_axis_tlast  (brt_tlast)
  );

  // --- output register ---
  axis_reg #(.DW(24)) u_oreg (
    .clk           (clk),
    .rst_n         (rst_n),
    .s_axis_tdata  (brt_tdata),
    .s_axis_tvalid (brt_tvalid),
    .s_axis_tready (brt_tready),
    .s_axis_tuser  (brt_tuser),
    .s_axis_tlast  (brt_tlast),
    .m_axis_tdata  (reg_tdata),
    .m_axis_tvalid (reg_tvalid),
    .m_axis_tready (reg_tready),
    .m_axis_tuser  (reg_tuser),
    .m_axis_tlast  (reg_tlast)
  );

  // --- in-line monitor (pass-through) ---
  axis_stats #(.DW(24), .V_ACTIVE(V_ACTIVE)) u_stats (
    .clk           (clk),
    .rst_n         (rst_n),
    .s_axis_tdata  (reg_tdata),
    .s_axis_tvalid (reg_tvalid),
    .s_axis_tready (reg_tready),
    .s_axis_tuser  (reg_tuser),
    .s_axis_tlast  (reg_tlast),
    .m_axis_tdata  (m_axis_tdata),
    .m_axis_tvalid (m_axis_tvalid),
    .m_axis_tready (m_axis_tready),
    .m_axis_tuser  (m_axis_tuser),
    .m_axis_tlast  (m_axis_tlast),
    .stats         (stats)
  );
endmodule
