# graphical-rtl の使い方（ファイル形式と編集ルール）

## ファイル

| ファイル | 内容 | 誰が編集するか |
|---|---|---|
| `<top>.yaml` | パラメータ、外部ポート、ノード（インスタンス）と接続 | AI / 人 / draw.io から import |
| `<top>.layout.yaml` | レイアウトのルール、図の座標、配線の折れ点、装飾 | ルールは人、座標はほぼ draw.io 経由 |
| `<top>.drawio` | 図 | 人（draw.io） |
| `<top>.lib.xml` | draw.io 図形ライブラリ（`make library` で生成） | 生成物 |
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
    params: {W: 1}         # 整数、トップのパラメータ名、SVリテラル、pkg::NAME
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
| `~u_sel_and.y` | 反転（図では入力側の端に白丸） |
| `1'b0`, `8'hFF`, `"'0"`, `"'1"` | 定数（サイズ付きリテラル、または `'0` / `'1`。YAML では `'0` を引用符で囲む） |
| `vid_pkg::MODE_A` | package の定数（enum 値など） |

線の ID は **入力側**（`<instance>.<port>`、出力ポートなら `<port>`）。1つの入力ピンの駆動元は1つだけ。

### 検査（すべてエラー。推測しない）

- 存在しないモジュール・ポート・パラメータ、トップにないパラメータ名の参照
- 未接続の入力ピン、使われていない出力ピン（`unused` に書けば可）、どこにもつながらない入力ポート
- 幅の不一致（定数の幅を含む）。enum と unpacked 配列は型名の一致を要求
- 型を決められない外部ポート（接続先のピンの型がばらばら → `type` を書く）
- トップのパラメータで幅が変わるポート（MVP では未対応）
- インスタンス名・ポート名・生成するネット名（`<inst>__<port>`）の衝突、YAML のキー重複、未知のフィールド

## 生成される SV

- ポートとパラメータは YAML の順。型は下位の元の型名（例 `vid_pkg::stats_t`、`logic signed [8:0]`）
- インスタンス間は `logic <type> <inst>__<port>;` を宣言して接続。インスタンスの出力がそのまま外部出力に出る場合は、ポートに直接つなぐ
- `assign` は、外部出力を定数・反転・入力ポートで駆動するときだけ
- 生成後に pyslang でコンパイルし、警告・エラーが1つでもあれば失敗にする

## draw.io での編集

`make library` で作った `<top>.lib.xml` を *File > Open Library* で開く。図形の属性は *Edit Data*（Ctrl/Cmd+M）で編集する。

| 図形 | 属性 |
|---|---|
| design（タイトル枠） | `top`, `filelist`, `logic_modules`, `param_<NAME>` |
| ブロック / ロジックノード | `instance`, `module`, `param_<NAME>`（空欄は既定値）, `unused`（カンマ区切り） |
| ピン（ブロックの子） | `port`。入力は左、出力は右。動かせない |
| 外部ポート | `name`, `dir`（input / output）, `type`（空欄なら接続先から） |
| 定数 | `value` |
| ネットラベル | `name`（トップのポート名。入力ならピンの左に置いて駆動、出力ならピンの右に置いて受ける） |

- 線はピンとピン（またはポート・定数）を結ぶ。向き（どちらから引いたか）は問わない
- export は、手で折れ点を付けていない線を図形を避けて自動配線する（別のネットとは重ならず、交差は少なめ）。
  自動配線の線にはスタイル `grtlRoute=<指紋>` が付き、折れ点を動かしていなければ import で保存されず、次の export で引き直される。
  折れ点を手で動かした線はそのまま `layout.yaml` に保存され、以後も保たれる
- ブロックを動かした後に線を引き直すには `make tidy`（generate してから図を作り直す）。draw.io で開いている図は開き直す
- 入力側の端の矢印を **oval（白丸）** にすると反転。ライブラリの「inverted wire」を使ってもよい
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
- ルールを変えたら `make generate`（`layout.yaml` の変更として検出され、図が作り直される）。
  色・ネットラベル・コストはすぐ効く。位置・間隔・並び順は、まだ配置されていない図形にだけ効くので、
  全体を置き直すには `make relayout`（ルール・装飾は残し、座標と手で付けた折れ点を捨てて置き直す）
- draw.io でルールを変えた場合は、import で `layout.yaml` に入り、次の export（`make tidy`）で反映される

## 同期（`make generate`）

`.<top>.sync.json` のハッシュと比べて、

| 変更されたもの | 動作 |
|---|---|
| なし | 何もしない |
| draw.io だけ | import（YAML のコメント・キー順・書式は残す） |
| YAML（接続 or 配置）だけ | export（配置のない図形は自動配置し、`layout.yaml` にも書く。入力ポートは左端・出力ポートは右端の列） |
| 両方 / 記録なし | 図を読み込んで YAML と比較。同じなら記録だけ更新、違えばエラーで止める |

そのあと SV を生成して pyslang で検査する。`make lint` / `make sim` は設計ディレクトリの Makefile（Verilator）を呼ぶ。

`make watch` は `entr` → `inotifywait` → Python のポーリング（`grtl watch`）の順に使えるものを使う。
