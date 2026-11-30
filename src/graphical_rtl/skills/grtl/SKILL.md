---
name: grtl
description: graphical-rtl（grtl）の設計 <top>.yaml を書く・直すときに使う。下位モジュールのインスタンスと接続、外部ポート、パラメータの追加や変更、grtl generate のエラーの修正、SystemVerilog のトップ（上位の接続）を作る依頼。Use when editing a graphical-rtl design (<top>.yaml / <top>.drawio) or wiring SystemVerilog modules into a top level with grtl.
license: MIT
compatibility: grtl コマンド（graphical-rtl）が必要
---

# grtl：接続を YAML で書き、図でレビューしてもらう

上位モジュールは SystemVerilog で書かず、接続（`<top>.yaml`）だけを書く。`grtl` がそこから図（`<top>.drawio`）と SV（`gen/<top>.sv`）を作り、人は図でレビューする。

## 手順

1. **今の状態に揃える**：`grtl generate <top>.yaml`。人が図に加えた変更が YAML に入る。新しい設計なら `grtl new <top> --filelist <下位>.f --no-open`
2. **部品を調べる**：`grtl modules <top>.yaml`（YAML が無ければ `grtl modules <下位>.f`）。モジュールの説明・パラメータ・ポートと、どの設計でも使える標準の部品が出る。下位の SV を読むのは、ここで足りないときだけ
3. **`<top>.yaml` を編集する**：書式は [reference.md](reference.md)。既存のコメントとキーの順は残す
4. **`grtl generate <top>.yaml`**：エラーが無くなるまで 3 に戻る。`warning:` は直さず、報告に含める
5. **`grtl diff <top>.yaml`** の出力を報告に貼り、レビューを頼む（git に前の版があるとき）。変更を色付けした図が `gen/<top>.diff.drawio` に出る。図を開いている人には、draw.io の「ファイルが変更されました」の帯をクリックしてもらう

lint やシミュレーションに渡すときは `-F gen/<top>.f`（Verilator の場合。`-f` ではパスが合わない）。

## 例

```yaml
top: gate_reg
ports:
  clk:   {dir: input}
  rst_n: {dir: input}
  en:    {dir: input}
  stop:  {dir: input}
  q:     {dir: output, from: u_ff.q}
nodes:
  u_and:
    kind: logic
    module: grtl_and
    connect: {a: en, b: "~stop"}
  u_ff:
    kind: logic
    module: grtl_dff_arn
    connect: {clk: clk, rst_n: rst_n, d: u_and.y}
```

- 線は**入力側**に書く：`connect` は「入力ピン: 駆動元」。出力ポートは `from:`
- 入力ピンはすべてつなぐ。使わない出力は `unused` に書く
- 信号の一部は `u_cam.px.r`、`"ctrl[5:0]"`（`[ ]` は引用符で囲む）。並べるなら `kind: concat`（`inputs:` は上位から、出力は `.y`）。このためだけの SV モジュールは要らない
- `kind` は、下位モジュールなら `block`、ゲートや FF のような小さな部品なら `logic`

## 守ること

- **書き換えてよいのは `<top>.yaml` だけ**。`.drawio`、`.lib.xml`、`gen/`、`.<top>.sync.json` は生成物。`.layout.yaml` は、見た目を頼まれたときに `rules:` だけ
- **エラーを消すためだけの変更をしない**。次は、依頼から意図が分かるときだけ書き、分からなければ人に聞く
  - 出力を `unused` にする
  - 入力に定数をつなぐ
  - `type` を足して幅を合わせる、パラメータを変えて幅を合わせる
  - `kind: stub` にする（モジュール名の間違いのことが多い。まず `did you mean` の候補を見る）
- **`grtl import` / `grtl export` で片側を捨てない**。「differ and both changed since the last sync」や、古い図の上書きのエラーで止まったら、違いを人に見せてどちらを採るか聞く
- **下位の SV を書いたり直したりしない**（頼まれたときを除く）。必要な部品が無ければ、何が足りないかを伝える

## エラーの読み方

| メッセージ | すること |
|---|---|
| `input is not connected` | 駆動元を `connect` に書く |
| `output is not connected` | 使う先があるはずなら、つなぎ忘れ。本当に使わないなら `unused` |
| `input port 'x' is not connected` | つなぎ忘れか、要らないポート。人に聞く |
| `width mismatch: a -> b (8 vs 9 bits)` | つなぐ先か `params` の間違い。`grtl modules` で幅を見る |
| `module 'x' is not in the file list` / `has no port 'x'` | 打ち間違い。候補か `grtl modules` を見る |
| `cannot infer its type` | 外部ポートに `type` を書く（一部しか使わない、concat にしかつながらないなど） |
| `put bits in quotes` | `[ ]` を含む駆動元を `"..."` で囲む |
