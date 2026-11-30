# graphical-rtl

上位モジュールの接続を draw.io でグラフィカルに書き、SystemVerilog に変換するツール（MVP）。
背景と方針は [docs/brief.md](docs/brief.md)、ファイル形式と編集ルールは [docs/usage.md](docs/usage.md)。

- 正は YAML：`<top>.yaml`（接続）＋ `<top>.layout.yaml`（座標・折れ点・装飾）
- `<top>.drawio` は YAML を編集・レビューするための画面
- 生成物は `gen/<top>.sv` と `gen/<top>.f`（下位と生成 SV のファイルリスト）：ネット宣言＋インスタンスだけの素直な SV（階層参照なし、型は下位の元の型名）。書き方は `sv:` で設定できる
- 下位が SV interface ポートを持つときは、図では1本の線、SV では interface インスタンスでつなぐ（[docs/usage.md](docs/usage.md#sv-interface-ポート)、例 `examples/vpipe_if/`）

```
            import                     generate
 .drawio  ─────────▶  .yaml + .layout.yaml  ─────────▶  gen/<top>.sv  ─▶ lint / sim
 (人が編集) ◀─────────  (AIが編集)
            export
```

## セットアップ

必要なもの：Python 3.12 以上（macOS 標準の python3 は古いので `brew install python`）と draw.io（`brew install --cask drawio`）。

```sh
git clone https://github.com/ya-uhs/graphical-rtl.git && cd graphical-rtl
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

これで `grtl` が使える。次からは、ターミナルを開いたら `source .venv/bin/activate` だけ。

### 左パネルへの登録

draw.io の左パネルに、標準の部品（ポート、定数、ゲート、FF など）の `graphical-rtl` を出す。draw.io ごとに1回だけ。

```sh
grtl setup            # draw.io を閉じてから実行する（取り除くときは grtl setup --remove）
```

draw.io を一時的に起動し、設定に部品の項目だけを足して閉じる（元の設定の控えの場所が表示される）。使えないときは手で登録する：

1. `grtl setup --print | pbcopy` でクリップボードに入れる
2. draw.io の *その他 > 設定... > JSON* に貼り付けて *適用*（既に内容があれば、`"libraries"` の項目だけを足す）
3. draw.io を再起動し、*＋ その他の図形* で `graphical-rtl` にチェックする

## 使い方

```sh
grtl open examples/vpipe/vpipe_top.yaml
```

図が draw.io で開く（コマンドはすぐ終わる）。描いて保存したら、YAML と SV に変換する。

```sh
grtl generate examples/vpipe/vpipe_top.yaml   # → vpipe_top.yaml と gen/vpipe_top.sv
```

変換は `grtl generate` を実行したときだけ行う。YAML を直接（または AI が）編集した場合も同じコマンドで、図と SV に反映される。
そのとき図を開いていれば、draw.io に「ファイルが変更されました」と出るので、その帯をクリックする（開き直してもよい）。

新しく描き始めるとき：

```sh
grtl new my_top                   # my_top.yaml と空の図を作って開く
grtl new my_top --filelist my.f   # 自分の SV を部品として使う場合
```

部品は2か所から置く：

| 部品 | 置き方 |
|---|---|
| ポート、定数、ネットラベル、反転線、分岐点、ゲート（AND / OR / NOT / NAND / NOR / XOR / XNOR）、MUX、FF、concat（結合）、stub（まだ書いていないモジュール） | 左パネルの `graphical-rtl`（`grtl setup` で登録）からドラッグ |
| 自分の SV のモジュール | 図の左の「部品置き場」から Cmd（Ctrl）+ ドラッグ |

信号の一部だけをつなぐには、線をダブルクリックして `[7:0]` や `.r` と打つ。
名前は `grtl generate` のときに `u_and`、`u_and2` … と自動で決まる。ポートと定数の名前はダブルクリックで変える。
draw.io 標準の図形（Electrical など）は絵なので、回路には使わない（[docs/usage.md](docs/usage.md#drawio-での編集)）。

| コマンド | 内容 |
|---|---|
| `grtl setup` | 標準の部品を draw.io の左パネルに登録する（1回だけ） |
| `grtl new <top>` | 新しい設計を作って開く |
| `grtl open <top>.yaml` | 図を YAML に合わせてから draw.io で開く。未変換の図は上書きしない |
| `grtl modules <top>.yaml` | 使えるモジュールの一覧（説明・パラメータ・ポート）。名前を続けるとそれだけ。`.f` も渡せる |
| `grtl skill` | AI 向けのスキルを、今のフォルダの `.claude/skills/grtl/` に置く |
| `grtl symbols <top>.yaml` | 下位モジュールの見た目（プロジェクトのシンボル）を draw.io で描く |
| `grtl generate <top>.yaml` | 変換する（図と YAML のうち変わった側から同期 → SV 生成と検査）。`--tidy` で図も描き直す（線の引き直し） |
| `grtl diff <top>.yaml` | 前の版（git の HEAD）からの変更を一覧と色付きの図で（`--png` で画像も） |
| `grtl check <top>.yaml` | 図・YAML・ライブラリの一致と生成 SV の検査（CI 用。書くのは生成 SV だけ） |
| `grtl export <top>.yaml` | YAML を採用して図を作り直す（線の引き直し。`--relayout` で全部置き直す） |
| `grtl import <top>.drawio` | 図を採用して YAML を書き換える |
| `grtl library <top>.yaml` | 全部の部品の draw.io ライブラリ `<top>.lib.xml` を作る（`generate` でも更新される） |

SV の出力先は、実行したフォルダの `gen/`（`-o` で変更）。

図を開いたまま YAML が変わり、古い図を保存してしまった場合は、YAML 側の変更を上書きせずに止まる。
前回の同期以降に図と YAML の **両方** が変わっていて内容が違うときも、何も書き換えずに止まる。
どちらで何を変えたかが表示されるので、`grtl import`（図を採用）か `grtl export`（YAML を採用）で選ぶ。採用しなかった側は `.bak` に残る。

### AI に書かせる

設計のリポジトリで一度、次を実行して git に入れておく。

```sh
grtl skill        # .claude/skills/grtl/ に置く
```

Claude Code などの AI が、YAML の書き方・手順・やってはいけないこと（エラーを消すためだけの `unused` や stub など）を知った状態で
接続を書く。人は `grtl diff` と図でレビューする（[docs/usage.md](docs/usage.md#ai-に書かせるgrtl-skill)）。

### エラーの例

import は曖昧なものを推測しない。エラーには draw.io の図形 ID が付く（*Edit > Find* や *Edit Data* で確認できる）。

```
error: vpipe_top.drawio: cannot import:
  u_bright.offset: input is not connected  [cell: pin:u_bright.offset]
  u_bright.s_axis_tdata: width mismatch: u_mux.m_axis_tvalid -> u_bright.s_axis_tdata (1 vs 24 bits)  [cell: wire:u_bright.s_axis_tdata]
```

## 構成

| パス | 内容 |
|---|---|
| `src/graphical_rtl/schema.py` | YAML スキーマ（pydantic）。ノードは `kind` による判別共用体で、種類を後から増やせる |
| `src/graphical_rtl/svlib.py` | pyslang で下位モジュールを elaborate（パラメータ適用後のポート型・幅、元の型名） |
| `src/graphical_rtl/check.py` | 検査と接続の解決（未接続・幅不一致・名前衝突など） |
| `src/graphical_rtl/generate.py` | YAML → SV |
| `src/graphical_rtl/export.py` / `importer.py` | YAML ⇄ draw.io（新しい図形の自動配置を含む） |
| `src/graphical_rtl/library.py` / `tray.py` | 部品の図形（ライブラリと部品置き場） |
| `src/graphical_rtl/gates.py` / `parts/*.sv` | 汎用部品（同梱の SV）とゲートの形 |
| `src/graphical_rtl/modules.py` | モジュールの一覧（`grtl modules`） |
| `src/graphical_rtl/skill.py` / `skills/` | AI 向けのスキル（`grtl skill`） |
| `src/graphical_rtl/concat.py` | 結合（concat）の図形 |
| `src/graphical_rtl/stubs.py` | stub（まだ書いていないモジュール） |
| `src/graphical_rtl/symbols.py` | プロジェクトのシンボル（`symbols.drawio`） |
| `src/graphical_rtl/setup.py` | draw.io の左パネルへの登録（`grtl setup`） |
| `src/graphical_rtl/refresh.py` | 下位モジュールの変更を図のピンと部品置き場に反映、部品の名前付け |
| `src/graphical_rtl/route.py` | 図形を避ける配線（A* と引き直し） |
| `src/graphical_rtl/junctions.py` | 分岐の黒点 |
| `src/graphical_rtl/diff.py` | 版の間の差分と、変更を色付けした図 |
| `src/graphical_rtl/sync.py` / `cli.py` | ハッシュによる同期方向の判定、古い図の検出、`grtl` コマンド |
| `examples/vpipe/` | 題材。`vpipe_top.yaml` / `.layout.yaml` / `.drawio` が入力、`rtl/golden/vpipe_top.sv` が正解 |
| `examples/vpipe_if/` | 同じ回路を `axis_if` の interface ポートで。生成した `vpipe_core` を手書きの `rtl/shell/vpipe_top.sv` で包んで vpipe の TB を流す |

## MVP の範囲と制限

できること：1階層。ブロック、ロジックノード、外部ポート、定数、反転、信号の一部（`[7:0]`、`.r`）、結合（concat）、トップのパラメータで決まる幅、SV interface ポート。新しい図形の単純な自動配置（ブロックは列に並べ、なるべく線がまっすぐになる位置に置く。入力ポートは左端、出力ポートは右端に1列で揃える）、図形を避ける配線（export 時）、ネットラベル（clk などを線の代わりにピン横のラベルで描く）、信号ごとの色。レイアウトのルールは `<top>.layout.yaml` の `rules:` で設定する（[docs/usage.md](docs/usage.md#レイアウトのルール)）。

まだできないこと（スキーマは拡張できる形にしてある）：

- 階層、パラメータノード、generate for / if
- draw.io でブロックを動かすと、既存の折れ点は動かないので線が図形に被ることがある → `grtl generate --tidy`
- 初めて図を作るときは、ブロックが多いと時間がかかる（[docs/usage.md](docs/usage.md#図形と属性)）。2回目からは変わった線だけ引く
- 自動配線は1本ずつ経路探索して数回引き直す方式で、交差がゼロになるとは限らない。多いときは `rules`（ネットラベル、間隔、コスト）で調整する（[docs/usage.md](docs/usage.md#レイアウトのルール)）
- 図の中のブロック1個だけの色や形を変えても、図を作り直すと戻る。モジュールごとの見た目は `grtl symbols` で変える

## 開発・動作確認用（使うだけなら不要）

Makefile は、このツール自体の開発と、サンプルの動作確認のためのもの。Verilator が要るのは `lint` / `sim` / `check` と `test` の一部だけ。

```sh
brew install uv && uv sync  # 開発環境（Makefile は uv を使う）
brew install verilator      # 5.054 で確認
make generate               # grtl generate と同じ
make lint                   # 生成した SV を Verilator で lint
make sim                    # vpipe の TB を実行（PASS でなければ失敗する）
make check                  # grtl check + lint
make tidy / make relayout   # generate のあと export / export --relayout
make test                   # pytest（往復一致・golden との接続一致・lint・TB を含む）
make typecheck              # pyright (strict)
make e2e                    # 本物の draw.io を、専用の設定でマウスとキーから操作する（約6分）
```

`make test`（CI で動く）は論理だけを確かめる：YAML → SV、エラーにすべきもの、図との変換、編集を消さないこと。
draw.io での操作と見た目は `make e2e` で確かめる。図に関わる変更は、コミットの前にこれを通す。

対象は既定で vpipe。別の設計は `make generate lint sim DESIGN=examples/vpipe_if/vpipe_core.yaml` のように指定する。

## ライセンス

[MIT](LICENSE)。ただし、設計に入る RTL には著作権表示は要らない：

- 同梱の部品（`src/graphical_rtl/parts/*.sv`、`gen/grtl_parts/` に出るもの）は [MIT-0](src/graphical_rtl/parts/LICENSE)
- `grtl` が生成したもの（`gen/<top>.sv`、stub の雛形、図）には、このツールのライセンスは及ばない
