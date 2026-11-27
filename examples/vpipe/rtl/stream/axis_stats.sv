// axis_stats: in-line stream monitor (pass-through, zero latency).
//   Counts lines/frames on the stream that passes through it.
//   Inserted in-line instead of "tapping" a stream, so the block diagram
//   stays a clean chain of AXI4-Stream interfaces.
module axis_stats #(
  parameter int DW       = 24,
  parameter int V_ACTIVE = 8
) (
  input  logic            clk,
  input  logic            rst_n,
  input  logic [DW-1:0]   s_axis_tdata,
  input  logic            s_axis_tvalid,
  output logic            s_axis_tready,
  input  logic            s_axis_tuser,
  input  logic            s_axis_tlast,
  output logic [DW-1:0]   m_axis_tdata,
  output logic            m_axis_tvalid,
  input  logic            m_axis_tready,
  output logic            m_axis_tuser,
  output logic            m_axis_tlast,
  output vid_pkg::stats_t stats
);
  logic [15:0] line_in_frame;

  assign m_axis_tdata  = s_axis_tdata;
  assign m_axis_tvalid = s_axis_tvalid;
  assign m_axis_tuser  = s_axis_tuser;
  assign m_axis_tlast  = s_axis_tlast;
  assign s_axis_tready = m_axis_tready;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      stats         <= '0;
      line_in_frame <= '0;
    end else if (s_axis_tvalid && m_axis_tready && s_axis_tlast) begin
      stats.line_cnt <= stats.line_cnt + 1'b1;
      if (line_in_frame == 16'(V_ACTIVE - 1)) begin
        line_in_frame   <= '0;
        stats.frame_cnt <= stats.frame_cnt + 1'b1;
      end else begin
        line_in_frame <= line_in_frame + 1'b1;
      end
    end
  end
endmodule
