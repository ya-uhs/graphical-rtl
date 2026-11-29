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

```sh
uv sync                     # Python 3.12 + pyslang 12.2.0 (固定) / pydantic / ruamel.yaml
brew install verilator      # lint / sim 用（5.054 で確認）
brew install --cask drawio  # 図の編集（任意。CLI でのテストにも使う）
```

## 使い方（vpipe の例）

```sh
make generate    # 変更された側から同期（draw.io→YAML か YAML→draw.io）→ gen/vpipe_top.sv 生成と検査
make lint        # Verilator lint（警告ゼロ）
make sim         # vpipe の TB を生成トップで実行 → PASS
make watch       # .drawio / .yaml の保存を検知して generate + lint
make library     # draw.io 図形ライブラリ examples/vpipe/vpipe_top.lib.xml を生成（generate でも更新）
make tidy        # generate のあと、YAML から図を作り直す（ブロックを動かした後の配線の引き直し）
make relayout    # generate のあと、レイアウトのルールで全部置き直す（座標を捨てる）
make diff        # 前の版（REV=HEAD）からの変更を一覧と色付きの図 gen/vpipe_top.diff.drawio/.png で
make check       # CI 用：図・YAML・ライブラリの一致、生成 SV の検査、lint（ファイルは書き換えない）
make test        # pytest（往復一致・golden との接続一致・lint・TB を含む）
make typecheck   # pyright (strict)
```

別の設計は `make generate DESIGN=path/to/<top>.yaml`。interface 版の例は
`make generate lint sim DESIGN=examples/vpipe_if/vpipe_core.yaml`。

### 作業ループ

1. draw.io で `examples/vpipe/vpipe_top.drawio` を開く。図形は *File > Open Library* で `vpipe_top.lib.xml` を読み込んで使う
2. 編集して保存 → `make generate`（または `make watch` を回しておく）
3. `make sim` で動作確認

YAML を直接（または AI に）編集した場合も同じ `make generate` で、図が YAML から作り直される。
draw.io で開いたままの古い図を保存してしまった場合は、YAML 側の変更を上書きせずに止まる。
AI の変更は `make diff` で、変わった所を色付けした図で確認できる。
前回の同期以降に **両方** が変更されていて内容が違うときは、何も書き換えずにエラーで止まる。
どちらを残すかを `uv run grtl import <top>.drawio`（図を採用）または `uv run grtl export <top>.yaml`（YAML を採用）で選ぶ。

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
| `src/graphical_rtl/library.py` | draw.io 図形ライブラリの生成 |
| `src/graphical_rtl/route.py` | 図形を避ける配線（A* と引き直し） |
| `src/graphical_rtl/diff.py` | 版の間の差分と、変更を色付けした図 |
| `src/graphical_rtl/sync.py` / `cli.py` | ハッシュによる同期方向の判定、古い図の検出、`grtl` コマンド |
| `examples/vpipe/` | 題材。`vpipe_top.yaml` / `.layout.yaml` / `.drawio` が入力、`rtl/golden/vpipe_top.sv` が正解 |
| `examples/vpipe_if/` | 同じ回路を `axis_if` の interface ポートで。生成した `vpipe_core` を手書きの `rtl/shell/vpipe_top.sv` で包んで vpipe の TB を流す |

## MVP の範囲と制限

できること：1階層。ブロック、ロジックノード、外部ポート、定数、反転、SV interface ポート。新しい図形の単純な自動配置（ブロックは列に並べ、なるべく線がまっすぐになる位置に置く。入力ポートは左端、出力ポートは右端に1列で揃える）、図形を避ける配線（export 時）、ネットラベル（clk などを線の代わりにピン横のラベルで描く）、信号ごとの色。レイアウトのルールは `<top>.layout.yaml` の `rules:` で設定する（[docs/usage.md](docs/usage.md#レイアウトのルール)）。

まだできないこと（スキーマは拡張できる形にしてある）：

- 階層、スライス／結合、パラメータノード、generate for / if
- トップのパラメータに依存するポート幅（検出してエラーにする）
- 配線の引き直しは export 時だけ。draw.io でブロックを動かすと、既存の折れ点は動かないので線が図形に被ることがある → `make tidy`
- 自動配線は1本ずつ経路探索して数回引き直す方式で、交差がゼロになるとは限らない。多いときは `rules`（ネットラベル、間隔、コスト）で調整する（[docs/usage.md](docs/usage.md#レイアウトのルール)）
- draw.io 上でライブラリ図形のスタイル（色など）を変えても保存されない（装飾＝ライブラリ外の図形は保存される）
