# graphical-rtl の使い方（ファイル形式と編集ルール）

## ファイル

| ファイル | 内容 | 誰が編集するか |
|---|---|---|
| `<top>.yaml` | パラメータ、外部ポート、ノード（インスタンス）と接続 | AI / 人 / draw.io から import |
| `<top>.layout.yaml` | レイアウトのルール、図の座標、配線の折れ点、装飾 | ルールは人、座標はほぼ draw.io 経由 |
| `<top>.drawio` | 図 | 人（draw.io） |
| `<top>.lib.xml` | draw.io 図形ライブラリ（`grtl generate` / `grtl library` で生成） | 生成物 |
| `.<top>.sync.json` | 前回同期時の3ファイルのハッシュ | ツール（git 管理しない） |
| `gen/<top>.sv` | 生成した SV | 生成物 |

ファイル名の `<top>` は YAML の `top:` と一致させる。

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

## 生成される SV

- ポートとパラメータは YAML の順。型は下位の元の型名（例 `vid_pkg::stats_t`、`logic signed [8:0]`）
- インスタンス間は `logic <type> <inst>__<port>;` を宣言して接続。インスタンスの出力がそのまま外部出力に出る場合は、ポートに直接つなぐ
- `assign` は、外部出力を定数・反転・入力ポートで駆動するときだけ
- 生成後に pyslang でコンパイルし、警告・エラーが1つでもあれば失敗にする
- 同じ場所にファイルリスト `<top>.f` も出す。下位（設計の `filelist` を展開したもの、`+incdir+`/`+define+` を含む）と生成した `<top>.sv` を、リスト自身からの相対パスで並べる。Verilator では `-F gen/<top>.f`（リストの場所を基準に読む指定。`-f` は今のフォルダが基準になる）。ほかのツールでも同じ意味の指定で渡す

### 書き方の設定（`sv:`）

`<top>.yaml` の `sv:` で、生成する SV の書き方を変えられる（意味は変わらない）。draw.io ではタイトル枠の `sv_*` 属性に入り、往復しても消えない。

```yaml
sv:
  net_name: '{inst}__{port}'   # インスタンス出力のネット名。{inst} と {port} を必ず含む
  indent: 2                    # インデント幅
  align: true                  # 宣言・接続を列で揃える（false なら .a(x) と詰める）
  params: inline               # inline: #(.W(1)) / multiline: 1行に1つ
  default_nettype_none: false  # true: `default_nettype none で囲む
  header: ['Copyright (c) ...', 'Top: {top}']   # 先頭のコメント行（{top} {source} を置換）
```

ネット名が他の名前やキーワードとぶつかる場合、別々のピンが同じネット名になる場合はエラー。

## draw.io での編集

部品は左パネルの `graphical-rtl`（[README](../README.md#左パネルへの登録)）と、図の左の部品置き場から置き、線でつなぐ。
draw.io 標準の Logic Gates は絵だけなので使わない（線をつなぐと、代わりに使う部品を知らせる）。

- **部品の名前**：置いたばかりの `u_and?` は、`grtl generate` のときに空いている名前（`u_and`、`u_and2` …）に決まる。図にも書き戻すので、
  draw.io の「ファイルが変更されました」の帯をクリックする

### 部品置き場

ファイルリストのモジュールが、図の左に並ぶ。**Cmd（Ctrl）+ ドラッグ**でコピーして置く。

- 置き場の中身は回路に含まれない。`grtl open` / `generate` のたびに、足りない部品や増えたモジュールが反映される。動かした位置は保たれる
  （図を作り直しても同じ）。コピーせずに引き出した部品は回路の一部になり、置き場には新しいものが補充される
- 置き場は `parts` レイヤーにある。画像にするときは draw.io のレイヤー（Cmd/Ctrl+Shift+L）で隠せる
- `<top>.layout.yaml` の `rules:` の `parts`：`modules`（既定。ファイルリストのモジュールだけ）／`all`（標準の部品も図に出す。左パネルに登録しない場合）／`none`（出さない）
- `<top>.lib.xml` は全部の部品の draw.io ライブラリ（自動生成。使わなくてよい）

### 汎用部品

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

### 信号の一部と結合

**一部だけをつなぐ**：線をダブルクリックして、`[7:0]`、`[3]`、`.r`、`.r[3:0]` のように打つ（1本の線に1つ）。ネットラベルなら、名前に続けて
`ctrl[5:0]` と打つ。分岐点を使うときは、分岐した後の線に書く。線の上にそれ以外の文字を書くとエラー（メモは線の外に置く）。

**結合する**：左パネルの concat（濃い色の箱）を置き、左のピンに上から順に（**上が上位**）つなぐ。入力を足すには、左パネルの
「input of a concat」を箱の上に落とす（箱の中のピンをコピーしてもよい）。要らないピンは消す。名前は箱をダブルクリックして変える。
ピンの横の範囲（`[7:6]`）は `grtl generate` が書く。

### stub（まだ書いていないモジュール）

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

### プロジェクトのシンボル

下位モジュールの見た目を自分で描ける。

```sh
grtl symbols my_top.yaml             # symbols.drawio を作って開く（YAML に symbols: symbols.drawio を足す）
grtl symbols my_top.yaml grtl_and    # モジュールを指定して足す（標準の部品でもよい）
```

draw.io で、図形の**形・色・大きさ・文字・ピンの高さ**を変えて保存し、`grtl open` か `grtl generate` を実行すると、
図と部品置き場がその見た目になる。SV は変わらない。

- 描き直していないモジュールは、今までどおりの四角（大きさは自動）
- 文字はダブルクリックで変える。`%instance%` がインスタンス名、`%module%` がモジュール名になる
- 入力ピンは左端、出力ピンは右端に置かれる（横位置は揃える）。高さは 10px 単位。ピンに `noLabel=1` を付けると名前を出さない
- 1モジュールにつき図形1つ。回転した図形と、中に別の図形を入れたものは使えない
- 下位のポートが変わると、シンボルにもピンが足される
- `symbols:` は YAML からの相対パス。複数の設計で同じファイルを使ってよい。git に入れる

### 下位モジュールが変わったとき

`grtl open` / `generate` のときに、図のブロックのピンを今のモジュールに合わせる（YAML がエラーでも、未変換の編集があっても行う）。

- 増えたポートのピンは、空いている場所に足す（順番は次に図を作り直すときに整う）。つなぐまでは `input is not connected`
- 無くなったポートは、線が残っていれば赤い破線のピンとして残る。線を消すか、別のピンにつなぎ替える
- 打ち間違えた名前には候補が出る：`module 'axis_rag' is not in the file list (did you mean axis_reg?)`

### 図形と属性

- **名前の変え方**：ポート・ネットラベル・定数・ゲートはダブルクリックして打ち替える。ブロックのインスタンス名やパラメータは *データを編集*（Edit Data、Ctrl/Cmd+M）。
  改名しても YAML での位置とコメント、SV のポート順は変わらない
- **図形は属性 `grtl` で判別する**（形や色は見ない）。draw.io の標準の図形には属性がないので「装飾」になり、SV には出ない。
  部品でない図形どうしの線や、どこにもつながっていない線は、import のたびに `warning:` で知らせる
- **図を開いている間に YAML から図が作り直されたとき**：draw.io に「ファイルが変更されました」と出る。帯をクリックするか、保存時に「マージ」を選ぶと取り込まれる。
  「上書き」を選ぶと古い図が保存され、`grtl` はそれを import せずに止まる（[古い図での上書きを防ぐ](#古い図での上書きを防ぐ)）。
  draw.io は保存してから約5秒の間の書き換えに気づかず、このときは帯が出ない。`grtl generate` が `note: ... reopen it` と知らせるので、図を開き直す

| 図形 | 属性 |
|---|---|
| design（タイトル枠） | `top`, `filelist`, `logic_modules`, `param_<NAME>` |
| ブロック / ロジックノード | `instance`, `module`, `param_<NAME>`（空欄は既定値）, `unused`（カンマ区切り） |
| ピン（ブロックの子） | `port`。入力は左、出力は右。動かせない |
| 外部ポート | `name`, `dir`（input / output）, `type`（空欄なら接続先から） |
| 結合（concat） | `instance`。子のピンのうち左が入力（上から）、`dir=output` が出力 |
| 定数 | `value` |
| ネットラベル | `name`（トップのポート名。一部なら `ctrl[5:0]`。入力ならピンの左に置いて駆動、出力ならピンの右に置いて受ける） |

- 線はピンとピン（またはポート・定数）を結ぶ。向き（どちらから引いたか）は問わない
- export は、手で折れ点を付けていない線を図形を避けて自動配線する（別のネットとは重ならず、交差は少なめ）。
  自動配線の線にはスタイル `grtlRoute=<指紋>` が付き、折れ点を動かしていなければ import で保存されない。
  折れ点を手で動かした線はそのまま `layout.yaml` に保存され、以後も保たれる
- YAML を変えたときは、**今も使える自動配線はそのまま残し**、変わった線だけを引く（図の差分が小さく、速い）。新しいブロックやその線を避けられない線、
  つなぎ先が変わった線は引き直す。全部を引き直すのは `grtl generate --tidy`、`grtl export`、`rules:` の `bend_cost` / `cross_cost` を変えたとき
- 初めて図を作るときは全部の線を引くので、ブロックが多いと時間がかかる（40 ブロックに clk / rst_n などを全部線で引くと約 40 秒）。
  5 秒を超えたら、ラベルにすると速くなるポートを知らせる
- ブロックを動かした後に線を引き直すには `grtl generate --tidy`（位置と手で付けた折れ点はそのまま、残りの線を引き直す）
- 入力から出力へ逆向きに引いた線は、`grtl generate` のときに向きを直す
- 入力側の端の矢印を **oval（白丸）** にすると反転。ライブラリの「inverted wire」を使ってもよい
- **交差と分岐**：別の信号との交差は弧で跨ぎ、同じ信号の分岐には黒点が付く（export が付ける。黒点は SV に影響しない）。
  線やブロックを動かして位置が合わなくなった黒点は、次の `grtl generate` で消える（`--tidy` で付け直す）
- **線を途中で枝分かれさせる**には、左パネルの junction（draw.io の waypoint）を置き、駆動側の線を1本、行き先の線を何本でもつなぐ。
  junction からは、マウスを乗せると出る青い矢印を、行き先までドラッグする（丸をドラッグすると junction が動く）。
  図を作り直すと、ふつうの線と黒点になる
- 定数とネットラベルは1つのピンにだけつなぐ（複数のピンにはコピーして使う）
- 図形をコピーするとインスタンス名が重複するので、`instance` を書き換える
- ライブラリ外の図形（テキスト、枠、別ページ）は装飾として `layout.yaml` に保存され、export でも残る。ブロックの中に入れた図形はエラー

### import がエラーにするもの

浮いた線、属性のない図形につながった線、ブロック本体（ピンでない所）につながった線、出力同士・入力同士の線、
1つのピンへの複数の線、`instance` / `module` のない図形、同じインスタンス名、古いピン（モジュールにないポート）、
出力側の端の白丸、そして上の「検査」すべて。エラーには図形 ID（`[cell: ...]`）が付く。

## レイアウトのルール

`<top>.layout.yaml` の先頭の `rules:`（draw.io ではタイトル枠の *Edit Data* の `rule_*`）で、export の描き方を調整できる。

```yaml
rules:
  net_labels: [clk, rst_n, s_axis_*]  # 線の代わりにピンの横にラベルで描くポート（glob）
  parts: modules       # 図の左の部品置き場。modules / all / none
  jumps: true          # 別の信号との交差を弧で跨ぐ（false で十字のまま）
  dots: true           # 分岐に黒点を付ける
  port_order: pin      # ポート列の並び。pin: つながるピンの高さ順（交差が少ない）/ yaml: YAMLの順
  column_gap: 200      # ブロックの列の間隔
  row_gap: 80          # 縦に並ぶブロックの間隔（線の通り道）
  bend_cost: 40        # 配線の曲がりのコスト（線の長さ px 換算）
  cross_cost: 120      # 配線の交差のコスト。ピンの直前での交差はこの3倍
  colors: {clk: '#e07000', rst_n: '#7e3fbf'}   # 信号の色（glob → 色）
```

- **色**：パターンは、トップのポート名か、駆動元のピン `<instance>.<port>`（例 `u_sel_reg.q`）にマッチする。
  色が付くのは線・ネットラベル・ポート。上から順に見て最初にマッチしたものを使う。
  色は `#rrggbb` / `#rgb` / 色名。YAML では `#` がコメントになるので引用符で囲む（`'#e07000'`）。
  draw.io のタイトル枠では `rule_colors` に `clk=#e07000, rst_n=#7e3fbf` の形で書く

- **ネットラベル**：入力ポートならそれが駆動するピンの左に、出力ポートならそれを駆動するピンの右に、
  ポート名のラベルを置いて短い線でつなぐ（ポート本体は左端／右端の列に残る）。clk / rst_n のように多くのブロックへ行く線や、
  列をまたぐ長い線をなくせる。draw.io でラベルを手で置いた線は、ルールに関係なくラベルのまま保たれる
- ルールを変えたら `grtl generate`（`layout.yaml` の変更として検出され、図が作り直される）。
  色・ネットラベル・コストはすぐ効く。位置・間隔・並び順は、まだ配置されていない図形にだけ効くので、
  全体を置き直すには `grtl generate` のあと `grtl export --relayout`（ルール・装飾は残し、座標と手で付けた折れ点を捨てて置き直す）
- draw.io でルールを変えた場合は、import で `layout.yaml` に入り、次の export（`grtl export`）で反映される

## 同期（`grtl generate`）

`.<top>.sync.json` のハッシュと比べて、

| 変更されたもの | 動作 |
|---|---|
| なし | 何もしない |
| draw.io だけ | import（YAML のコメント・キー順・書式は残す） |
| YAML（接続 or 配置）だけ | export（配置のない図形は、既にあるブロックを避けて自動配置し、`layout.yaml` にも書く。入力ポートは左端・出力ポートは右端の列。今も使える線はそのまま） |
| 両方 / 記録なし | 図を読み込んで YAML と比較。同じなら記録だけ更新、違えばエラーで止める |

そのあと SV を生成して pyslang で検査する。

`grtl open` は図を開く前に YAML → 図 だけを行う。図 → YAML は行わず、図に未変換の変更があれば上書きせずに知らせる。
`grtl import` / `grtl export` で、相手に反映されていない変更を上書きするときは、元のファイルを `.bak` に残す。

### 古い図での上書きを防ぐ

export は図のタイトル枠に「どの YAML から作ったか」の印（`grtl_base`）を書き、同期の記録にも残す。
YAML 側の変更で図が作り直された後に、draw.io で開いたままだった古い図が保存されると、印が合わないので import せずに止まり、
import したら元に戻ってしまう YAML 側の変更を一覧で示す。draw.io で図を開き直して編集し直すか、図の方を採用するなら `grtl import <top>.drawio`。

## レビュー（`grtl diff`）

`grtl diff <top>.yaml`（既定は `--rev HEAD`、例 `--rev origin/main`）で、その版からの接続の変更を一覧表示し、
変更を色付けした図 `gen/<top>.diff.drawio`（`--png` を付け、draw.io CLI があれば `.png` も）を書く。

```
~ parameter H_ACTIVE: 16 -> 32
+ node u_and_en: logic lg_and2 #(W=1)
~ wire u_sel_and.a: cfg_use_tpg -> u_and_en.y
~ wire u_mux.sel: u_sel_reg.q -> ~u_sel_reg.q
```

図では、追加したブロック・ポート・線が緑、変更がオレンジ（パラメータの変更はタイトル枠）、外した・つなぎ替えた元の線が赤の破線（終点に ×）。
削除したブロック・ポートは凡例の枠に列挙する。比べるのは接続だけで、配置の変更は含めない。git を使わずにファイル同士を比べるなら
`grtl diff <top>.yaml --base old.yaml`。

## AI に書かせる（`grtl skill`）

`grtl skill` は、AI 向けのスキル（[Agent Skills](https://agentskills.io) 形式）を、実行したフォルダの `.claude/skills/grtl/` に書き出す。
設計のリポジトリの一番上で実行し、git に入れる。

- `SKILL.md`：手順、守ること、エラーの読み方。`reference.md`：YAML の書式（このファイルの該当する節と同じ内容）
- 内容は入っている `grtl` の版のもの。`grtl` を更新したら、もう一度実行する
- 手で書き足していたファイルは、`.bak` に残してから置き換える。プロジェクト独自の決まりは、別のスキルか CLAUDE.md に書くとよい
- Claude Code 以外の置き場所には `grtl skill --to <フォルダ>`

### モジュールの一覧（`grtl modules`）

下位の SV を開かなくても接続を書けるように、ファイルリストのモジュールの説明（モジュールのすぐ上のコメント）、パラメータ、ポートを出す。
標準の部品も1行ずつ出る。何も書き換えない。

```
$ grtl modules vpipe_top.yaml axis_mux2
axis_mux2 #(DW = 24)
  // axis_mux2: 2:1 AXI4-Stream selector (combinational)
  //   sel = 0 -> s0, sel = 1 -> s1. Change sel only between frames.
  input  sel             logic
  input  s0_axis_tdata   logic [DW-1:0]  (24 bits)
  ...
```

幅の `(24 bits)` は、パラメータが既定値のときのもの。新しい設計で YAML がまだ無ければ、ファイルリストを渡す（`grtl modules my.f`）。

## CI（`grtl check`）

`grtl check <top>.yaml` はファイルを書き換えずに（生成 SV だけは書く）次を確かめ、1つでも問題があれば失敗する：
YAML が正しい、図と YAML が一致している（`grtl generate` 忘れ）、図形ライブラリが最新、生成 SV が pyslang で警告なし。
`make check` はこれに Verilator の lint を足したもの（開発用）。
`.github/workflows/check.yml` は push / プルリクエストごとに `make check` / `make test` / `make typecheck` を回し、
プルリクエストでは変更の図（`*.diff.drawio`）を成果物として残す。
