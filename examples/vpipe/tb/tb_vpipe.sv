// tb_vpipe: self-checking testbench. Works with both the golden top and the
// Topwrap-generated top as long as the generated module is named vpipe_top
// and has the same ports. No hierarchical references into the DUT.
module tb_vpipe;
  import vid_pkg::*;

  localparam int H = 16;
  localparam int V = 8;

  logic clk = 0, rst_n = 0;
  always #5 clk = ~clk;

  logic              cfg_tpg_en = 0, cfg_use_tpg = 0;
  logic [1:0]        cfg_pattern = 0;
  logic signed [8:0] cfg_offset = 0;
  logic [23:0] s_tdata = 0;
  logic        s_tvalid = 0, s_tready, s_tuser = 0, s_tlast = 0;
  logic [23:0] m_tdata;
  logic        m_tvalid, m_tready, m_tuser, m_tlast;
  stats_t      stats;

  vpipe_top dut (
    .clk, .rst_n,
    .cfg_tpg_en, .cfg_use_tpg, .cfg_pattern, .cfg_offset,
    .s_axis_tdata (s_tdata),  .s_axis_tvalid(s_tvalid), .s_axis_tready(s_tready),
    .s_axis_tuser (s_tuser),  .s_axis_tlast (s_tlast),
    .m_axis_tdata (m_tdata),  .m_axis_tvalid(m_tvalid), .m_axis_tready(m_tready),
    .m_axis_tuser (m_tuser),  .m_axis_tlast (m_tlast),
    .stats
  );

  // backpressure: pseudo-random tready
  logic [7:0] lfsr = 8'hA5;
  always_ff @(posedge clk) lfsr <= {lfsr[6:0], lfsr[7] ^ lfsr[5] ^ lfsr[4] ^ lfsr[3]};
  assign m_tready = lfsr[0] | lfsr[2];

  // ---- reference model ----
  function automatic logic [7:0] sat(input int v);
    return (v < 0) ? 8'h00 : (v > 255) ? 8'hFF : 8'(v);
  endfunction
  function automatic logic [23:0] add_off(input logic [23:0] p, input int o);
    return {sat(int'(p[23:16]) + o), sat(int'(p[15:8]) + o), sat(int'(p[7:0]) + o)};
  endfunction
  function automatic logic [23:0] bar(input int x);
    case ((x * 8) / H)
      0: return 24'hFFFFFF; 1: return 24'hFFFF00; 2: return 24'h00FFFF; 3: return 24'h00FF00;
      4: return 24'hFF00FF; 5: return 24'hFF0000; 6: return 24'h0000FF; default: return 24'h000000;
    endcase
  endfunction

  typedef struct { logic [23:0] d; logic u; logic l; } beat_t;
  beat_t exp_q[$];
  function automatic beat_t mk(input logic [23:0] d, input logic u, input logic l);
    beat_t b; b.d = d; b.u = u; b.l = l; return b;
  endfunction
  bit    checking = 0;
  int    n_ok = 0, n_err = 0;

  always_ff @(posedge clk) begin
    if (checking && m_tvalid && m_tready) begin
      if (exp_q.size() == 0) begin
        // extra beats after the expected window are ignored
      end else begin
        // automatic: a static variable's initializer runs only once (Verilator >= 5.0xx)
        automatic beat_t e = exp_q.pop_front();
        if (m_tdata !== e.d || m_tuser !== e.u || m_tlast !== e.l) begin
          n_err++;
          if (n_err <= 10)
            $display("ERR  got d=%06h u=%0d l=%0d  exp d=%06h u=%0d l=%0d",
                     m_tdata, m_tuser, m_tlast, e.d, e.u, e.l);
        end else n_ok++;
      end
    end
  end

  task automatic wait_idle(int cycles);
    int quiet = 0;
    while (quiet < cycles) begin
      @(posedge clk);
      quiet = m_tvalid ? 0 : quiet + 1;
    end
  endtask

  initial begin
    repeat (5) @(posedge clk);
    rst_n = 1;

    // ---- phase 1: TPG color bars, offset -32, 2 frames ----
    cfg_offset = -9'sd32;
    for (int f = 0; f < 2; f++)
      for (int y = 0; y < V; y++)
        for (int x = 0; x < H; x++)
          exp_q.push_back(mk(add_off(bar(x), -32), (x == 0 && y == 0), (x == H - 1)));
    checking    = 1;
    cfg_use_tpg = 1;
    cfg_tpg_en  = 1;
    wait (exp_q.size() == 0);
    @(posedge clk);
    if (stats.frame_cnt < 2) begin n_err++; $display("ERR stats.frame_cnt=%0d", stats.frame_cnt); end
    cfg_tpg_en  = 0;
    cfg_use_tpg = 0;
    checking    = 0;
    wait_idle(20);

    // ---- phase 2: external input, ramp, offset +100 (saturates) ----
    cfg_offset = 9'sd100;
    repeat (5) @(posedge clk);
    checking = 1;
    for (int x = 0; x < H; x++)
      exp_q.push_back(mk(add_off({3{8'(x * 16)}}, 100), (x == 0), (x == H - 1)));
    for (int x = 0; x < H; x++) begin
      s_tdata  <= {3{8'(x * 16)}};
      s_tuser  <= (x == 0);
      s_tlast  <= (x == H - 1);
      s_tvalid <= 1;
      @(posedge clk);
      while (!s_tready) @(posedge clk);
    end
    s_tvalid <= 0;
    wait (exp_q.size() == 0);
    repeat (5) @(posedge clk);

    $display("checked %0d beats, %0d errors, stats: frames=%0d lines=%0d",
             n_ok + n_err, n_err, stats.frame_cnt, stats.line_cnt);
    if (n_err == 0 && n_ok == 2 * H * V + H) $display("PASS");
    else                                      $display("FAIL");
    $finish;
  end

  initial begin
    #200000;
    $display("FAIL: timeout");
    $finish;
  end
endmodule
