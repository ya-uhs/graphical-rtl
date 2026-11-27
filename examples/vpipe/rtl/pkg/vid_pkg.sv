// vid_pkg: shared types for the vpipe sample
package vid_pkg;
  typedef struct packed {
    logic [7:0] r;
    logic [7:0] g;
    logic [7:0] b;
  } rgb_t;

  typedef struct packed {
    logic [15:0] frame_cnt;  // completed frames (counted at EOL of last line)
    logic [15:0] line_cnt;   // completed lines in total
  } stats_t;
endpackage
