// axis_mux2: 2:1 AXI4-Stream selector (combinational)
//   sel = 0 -> s0, sel = 1 -> s1. Change sel only between frames.
module axis_mux2 #(
  parameter int DW = 24
) (
  input  logic          sel,
  input  logic [DW-1:0] s0_axis_tdata,
  input  logic          s0_axis_tvalid,
  output logic          s0_axis_tready,
  input  logic          s0_axis_tuser,
  input  logic          s0_axis_tlast,
  input  logic [DW-1:0] s1_axis_tdata,
  input  logic          s1_axis_tvalid,
  output logic          s1_axis_tready,
  input  logic          s1_axis_tuser,
  input  logic          s1_axis_tlast,
  output logic [DW-1:0] m_axis_tdata,
  output logic          m_axis_tvalid,
  input  logic          m_axis_tready,
  output logic          m_axis_tuser,
  output logic          m_axis_tlast
);
  assign m_axis_tdata   = sel ? s1_axis_tdata  : s0_axis_tdata;
  assign m_axis_tvalid  = sel ? s1_axis_tvalid : s0_axis_tvalid;
  assign m_axis_tuser   = sel ? s1_axis_tuser  : s0_axis_tuser;
  assign m_axis_tlast   = sel ? s1_axis_tlast  : s0_axis_tlast;
  assign s0_axis_tready = !sel && m_axis_tready;
  assign s1_axis_tready =  sel && m_axis_tready;
endmodule
