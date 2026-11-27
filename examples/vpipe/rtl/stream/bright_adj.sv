// bright_adj: per-channel brightness offset with saturation (1 pipeline stage)
module bright_adj (
  input  logic              clk,
  input  logic              rst_n,
  input  logic signed [8:0] offset,
  input  logic [23:0]       s_axis_tdata,
  input  logic              s_axis_tvalid,
  output logic              s_axis_tready,
  input  logic              s_axis_tuser,
  input  logic              s_axis_tlast,
  output logic [23:0]       m_axis_tdata,
  output logic              m_axis_tvalid,
  input  logic              m_axis_tready,
  output logic              m_axis_tuser,
  output logic              m_axis_tlast
);
  import vid_pkg::*;

  rgb_t in_pix, out_pix;
  assign in_pix = rgb_t'(s_axis_tdata);

  function automatic logic [7:0] sat_add(input logic [7:0] v, input logic signed [8:0] o);
    logic signed [10:0] s;
    s = $signed({3'b000, v}) + $signed({{2{o[8]}}, o});
    if (s < 0)         sat_add = 8'h00;
    else if (s > 255)  sat_add = 8'hFF;
    else               sat_add = s[7:0];
  endfunction

  always_comb begin
    out_pix.r = sat_add(in_pix.r, offset);
    out_pix.g = sat_add(in_pix.g, offset);
    out_pix.b = sat_add(in_pix.b, offset);
  end

  assign s_axis_tready = !m_axis_tvalid || m_axis_tready;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      m_axis_tvalid <= 1'b0;
      m_axis_tdata  <= '0;
      m_axis_tuser  <= 1'b0;
      m_axis_tlast  <= 1'b0;
    end else if (s_axis_tready) begin
      m_axis_tvalid <= s_axis_tvalid;
      m_axis_tdata  <= out_pix;
      m_axis_tuser  <= s_axis_tuser;
      m_axis_tlast  <= s_axis_tlast;
    end
  end
endmodule
