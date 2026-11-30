# `<top>.yaml` の書式

## 接続ファイル `<top>.yaml`

```yaml
top: vpipe_top
filelist: vpipe.f          # 下位モジュールのファイルリスト（このYAMLからの相対パス）
logic_modules: [lg_*]      # 図形ライブラリでロジックノードとして描くモジュール（glob）
parameters:                # トップのパラメータ（int）。下位へ名前で渡せる
  H_ACTIVE: 16
ports:
  clk:        {dir: input}                     # 型は接続先のピンから決まる
  cfg_offset: {dir: input, type: "logic signed [8:0]"}   # 明示してもよい（幅は検査される）
  stats:      {dir: output, from: u_stats.stats}         # 出力ポートは from で駆動元を書く
nodes:
  u_sel_reg:
    kind: logic            # block | logic（将来 slice / concat / param ... を追加できる）
    module: lg_reg
    params: {W: 1}         # 整数、トップのパラメータ名とその式（"W*2"）、SVリテラル、pkg::NAME
    connect:               # 入力ピン → 駆動元。全入力ピンを書く
      clk: clk
      rst_n: rst_n
      d: u_sel_and.y
    unused: []             # わざと使わない出力ピン
```

### 駆動元（`connect` の値と `from`）

| 書き方 | 意味 |
|---|---|
| `clk` | トップの入力ポート |
| `u_tpg.m_axis_tdata` | インスタンスの出力ピン |
| `u_cam.px.r`、`"ctrl[5:0]"`、`"u_cam.px.r[3]"` | 信号の一部（struct のメンバ、ビット、ビットの範囲） |
| `~u_sel_and.y` | 反転（図では入力側の端に白丸） |
| `1'b0`, `8'hFF`, `"'0"`, `"'1"` | 定数（サイズ付きリテラル、または `'0` / `'1`。YAML では `'0` を引用符で囲む） |
| `vid_pkg::MODE_A` | package の定数（enum 値など） |

`[ ]` を使うときは引用符で囲む（YAML では `[ ]` がリストになる）。範囲には数とトップのパラメータの式を書ける（`"c[N+3:N]"`）。
信号の一部だけを使う入力ポートは、幅が分からないので `type` を書く。SV ではその場に書かれる（`.d (u_cam__px.r)`）。

線の ID は **入力側**（`<instance>.<port>`、出力ポートなら `<port>`）。1つの入力ピンの駆動元は1つだけ。

### トップのパラメータで決まる幅

下位のパラメータに、トップのパラメータ名かその式を渡すと、ポートとネットの幅もその式で書かれる。

```yaml
parameters: {W: 32}
ports:
  a: {dir: input}                              # logic [W-1:0]（つながるピンから決まる）
  b: {dir: input, type: "logic [W/2-1:0]"}     # 自分で書いてもよい
nodes:
  u_fifo: {kind: block, module: fifo, params: {W: "W*2"}, connect: {din: u_cat.y}}
  u_cat: {kind: concat, inputs: [a, a]}
```

- 今の値でたまたま幅が合うだけのつなぎ方はエラー。パラメータを別の値（2組）にしても幅が合うかを確かめている：
  `u_g.d: width mismatch: a -> u_g.d (8 vs 9 bits when W = 9)`。試すのは 2 組なので、あらゆる値での一致を保証するものではない
- 定数は `'0` か `'1`（幅の決まった定数は、幅が変わると合わなくなる）
- ビットの範囲が別の値で外にはみ出すかどうかは調べない（`"a[N+3:N]"` の `N` の範囲は分からないため）
- 下位の中だけで分かる名前（import した package の定数など）や、unpacked 配列の要素数で決まる型は、トップに書けないのでエラー

### 結合（concat）

いくつかの信号を並べて1本にする。SV の `{a, b, c}` と同じで、**先に書いたものが上位**。

```yaml
nodes:
  u_cat:
    kind: concat
    inputs: [busy, "~err", "ctrl[5:0]"]
  u_regs:
    kind: block
    module: regs
    connect: {stat: u_cat.y}
```

- 出力は `<名前>.y`。幅は入力の合計。SV ではモジュールもネットも作らず、使う所に `{busy, ~err, ctrl[5:0]}` と書く
- 入力には、ポート、出力ピン、その一部、サイズ付きの定数、ほかの concat を書ける。2つ以上
- concat の一部（`u_cat.y[3:0]`）は書けない。元の信号から取る

### 検査（すべてエラー。推測しない）

- 存在しないモジュール・ポート・パラメータ、トップにないパラメータ名の参照
- 未接続の入力ピン、使われていない出力ピン（`unused` に書けば可）、どこにもつながらない入力ポート
- 幅の不一致（定数の幅を含む）。enum と unpacked 配列は型名の一致を要求
- 型を決められない外部ポート（接続先のピンの型がばらばら → `type` を書く）
- トップのパラメータの今の値でだけ合う幅（[上記](#トップのパラメータで決まる幅)）
- インスタンス名・ポート名・生成するネット名（`<inst>__<port>`）の衝突、YAML のキー重複、未知のフィールド
- SV interface の誤用（[下記](#sv-interface-ポート)）

## SV interface ポート

下位モジュールが `axis_if.slave s_axis` のような interface ポートを持つ場合、そのポートは**1本のピン・1本の線**として扱う（例：`examples/vpipe_if/`）。

```yaml
ports:
  s_axis: {dir: input}                       # 型は接続先のピンから決まる（axis_if.slave）
  m_axis: {dir: output, from: u_stats.m_axis}
nodes:
  u_mux:
    kind: block
    module: axis_mux2_if
    connect:
      s0_axis: s_axis            # interface 同士も普通の線と同じ書き方
      s1_axis: u_tpg.m_axis
```

- **ピンの向き**：modport のビット数で決める。出力の多い modport（master 側：データを出して ready を受ける）は右の出力ピン、それ以外は左の入力ピン。YAML の `connect` に書くのは入力ピン側
- **生成される SV**：外部ポートは方向なしで `axis_if.slave s_axis` と宣言。インスタンス間は駆動側ごとに interface インスタンス `axis_if #(.DW(24)) u_mux__m_axis ();` を1つ宣言して両側をつなぐ。外部出力へそのまま出る場合はポートに直接つなぐ
- **interface のパラメータ**：駆動側インスタンスに同じ名前のパラメータがあればその値（例 `axis_mux2_if #(.DW(..))` の `DW`）、なければ interface の既定値。受け側に同じ名前のパラメータがあって値が違えばエラー
- **検査**：
  - interface と信号、別の interface 同士、定数、反転（`~`）はつなげない
  - modport の組み合わせ：interface の各信号を駆動するのがちょうど1か所であること（master→slave は可。1つの master から2つの slave へ分岐すると tready が2か所から駆動されるのでエラー）。外部ポートは「外側から駆動される」として数える
  - interface の外部入力をそのまま外部出力に出すこと
- **対応しないもの**：modport のない interface ポート、generic interface（`interface p`）、interface ポートの配列、inout を含む modport、interface の中の1本だけを取り出す接続
- FPGA の最上位のように信号のポートが必要な所では、手書きのラッパーで包む（`examples/vpipe_if/rtl/shell/vpipe_top.sv`）

## 汎用部品

| 部品 | 内容 |
|---|---|
| `grtl_and` `grtl_or` `grtl_xor` `grtl_nand` `grtl_nor` `grtl_xnor` | 2 入力（`a`, `b` → `y`） |
| `grtl_not` | 反転（`a` → `y`） |
| `grtl_mux2` | `sel` が 1 なら `d1`、0 なら `d0` |
| `grtl_dff` | レジスタ（リセット無し） |
| `grtl_dff_arn` | レジスタ、非同期・負論理リセット（`rst_n`、値は 0） |
| `grtl_dff_arne` | 同上、イネーブル（`en`）付き |

FF の名前は `grtl_dff_` に続けて、リセットの方式（`a` 非同期 / `s` 同期）、`r`、負論理なら `n`、イネーブル付きなら `e`。
今あるのは上の3つで、`parts/` に SV を足せば増やせる。

どれも幅のパラメータ `W`（既定 1）を持つ。SV は同梱していて、使ったものだけが `gen/grtl_parts/` に出て `gen/<top>.f` に載る。
ファイルリストに同じ名前のモジュールがあれば、そちらを使う。汎用部品だけの設計なら `filelist` は要らない。

## stub（まだ書いていないモジュール）

下位の SV が無くても、ブロックを先に描いて生成できる。**stub と明記したものだけ**で、モジュール名の打ち間違いは今までどおりエラーになる。

draw.io では、左パネルの stub（破線のブロック）を置く。

- ブロックをダブルクリックしてモジュール名を書く（インスタンス名は `u_<モジュール名>` に決まる）
- ピンをダブルクリックして `din`、`din[7:0]`、`px : vid_pkg::rgb_t`、`s : axis_if.slave` のように書く。幅を書かなければ 1 ビット
- ピンを足すには、左パネルの stub 用のピンを stub の上に落とす。要らないピンは消す。位置は図を作り直すと揃う

YAML では次のように書く。

```yaml
nodes:
  u_filter:
    kind: stub
    module: my_filter
    ports:
      clk: input
      din: input [7:0]
      dout: output [15:0]
    connect: {clk: clk, din: x}
```

- `gen/grtl_stubs/my_filter.sv` にポートだけの雛形（出力は 0）を出し、`gen/<top>.f` に載せる。`grtl generate` のたびに `warning:` で知らせる
- 本物を書いてファイルリストに足すと、本物を使う。ポートが違えばエラー、同じなら `kind: block` にするよう知らせる
- 同じモジュールの stub が複数あれば、ポートは同じでなければならない。パラメータは `params:` に書けば `parameter int` になる
