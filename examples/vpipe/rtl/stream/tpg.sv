// tpg: test pattern generator (AXI4-Stream master)
//   tuser = SOF (first pixel of frame), tlast = EOL (last pixel of line)
//   pattern_sel: 0 = 8 color bars, 1 = horizontal gray ramp
module tpg #(
  parameter int H_ACTIVE = 16,
  parameter int V_ACTIVE = 8
) (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        enable,
  input  logic [1:0]  pattern_sel,
  output logic [23:0] m_axis_tdata,
  output logic        m_axis_tvalid,
  input  logic        m_axis_tready,
  output logic        m_axis_tuser,
  output logic        m_axis_tlast
);
  import vid_pkg::*;

  logic [15:0] x, y;
  rgb_t        pix;

  // color bars: W, Y, C, G, M, R, B, K
  function automatic rgb_t bar(input logic [2:0] idx);
    case (idx)
      3'd0: bar = '{8'hFF, 8'hFF, 8'hFF};
      3'd1: bar = '{8'hFF, 8'hFF, 8'h00};
      3'd2: bar = '{8'h00, 8'hFF, 8'hFF};
      3'd3: bar = '{8'h00, 8'hFF, 8'h00};
      3'd4: bar = '{8'hFF, 8'h00, 8'hFF};
      3'd5: bar = '{8'hFF, 8'h00, 8'h00};
      3'd6: bar = '{8'h00, 8'h00, 8'hFF};
      default: bar = '{8'h00, 8'h00, 8'h00};
    endcase
  endfunction

  always_comb begin
    if (pattern_sel == 2'd1) begin
      pix = '{x[7:0] << 4, x[7:0] << 4, x[7:0] << 4};
    end else begin
      pix = bar(3'((x * 8) / H_ACTIVE));
    end
  end

  assign m_axis_tdata  = pix;
  assign m_axis_tvalid = enable;
  assign m_axis_tuser  = (x == 0) && (y == 0);
  assign m_axis_tlast  = (x == 16'(H_ACTIVE - 1));

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      x <= '0;
      y <= '0;
    end else if (!enable) begin
      x <= '0;
      y <= '0;
    end else if (m_axis_tready) begin
      if (x == 16'(H_ACTIVE - 1)) begin
        x <= '0;
        y <= (y == 16'(V_ACTIVE - 1)) ? '0 : y + 1'b1;
      end else begin
        x <= x + 1'b1;
      end
    end
  end
endmodule
