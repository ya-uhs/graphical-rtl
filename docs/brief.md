# graphical-rtl: 図からRTLを生成するツール（MVP）

## 目的
- 描画ツール（draw.io）で上位の接続をグラフィカルに書き、SystemVerilogに変換する
- その効果として：仕様書のブロック図とRTLのずれをなくす／AIにはSVを書かせず接続（YAML）だけを書かせ、人は図でレビューする

## 基本方針
- 下位モジュールは手書きSV（検証済みライブラリ）。上位はそれらのインスタンスと接続だけ。まだ書いていないものは stub と明記して先に描ける
- ゲートレベルの回路図は対象外。簡単なロジック（AND/MUX/FF等）は極小SVモジュールを「ロジックノード」として置く（汎用のものはツールに同梱する）
- 正はYAML（接続ファイル＋配置ファイル）。draw.ioはYAMLを編集するための画面
- 変換は双方向：draw.io→YAML（import）、YAML→draw.io（export）、YAML→SV（generate）
- 生成するSVは普通の合成可能なSVで、凝った記述は避ける：ネット宣言＋インスタンスのみ。階層参照は使わない。interfaceは、下位モジュールがinterfaceポートを持つ場合にだけ使う。型は下位の元の型名（例：vid_pkg::rgb_t）をそのまま使う

## アーキテクチャ
- 言語：Python。SVの読み込みはpyslang（バージョン固定）。スキーマはpydantic、型チェックはpyright
- ファイル：
  - `<top>.yaml`：インスタンス、パラメータ、接続（AIが編集）
  - `<top>.layout.yaml`：座標、配線の折れ点、装飾（接続とは別ファイル）
  - `<top>.drawio`：人が編集する図
  - `symbols.drawio`（任意）：下位モジュールの見た目（プロジェクト固有のシンボル）。形と色だけで、接続には影響しない
  - 生成物：`gen/<top>.sv`
- IDの安定化：ブロック＝インスタンス名、線＝入力側の（インスタンス, ポート）
- draw.ioの図形ライブラリは、下位SVのポートから自動生成（ピン付き）。図形のカスタム属性にinstance/module/portを持たせる。入力ピンは左、出力ピンは右。下位モジュールは図の横の「部品置き場」に並べ、コピーして使う。標準の部品は draw.io の左パネルに登録する（`grtl setup`）
- `make generate`：前回同期時のハッシュと比べて、変更された側から変換する（draw.io→YAML、またはYAML→draw.io）。両方変更されていればエラーで止める。その後SV生成と検査
- AI への手引きは、設計側に置くスキル（`grtl skill`）。使えるモジュールとポートは `grtl modules` で調べ、下位のSVを読まなくても接続を書けるようにする
- `grtl open`：図をYAMLに合わせてからdraw.ioで開き、すぐ戻る。図→YAML/SVの変換は`generate`で明示的に行う（保存を検知した自動変換はしない）
- importは曖昧なものを推測しない：浮いた線、属性のない図形、未接続ピン、幅の不一致はエラー。エラーには図形IDも出す
- ライブラリ外の図形（テキスト、枠など）は「装飾」として配置ファイルに保存し、往復で消さない
- 想定する作業ループ：draw.ioを編集 → `make generate`（YAML/SV生成）→ `make sim` で動作確認
- 信号の一部は線の上の文字（`[7:0]`、`.r`）、結合は concat の箱で表す。SVではその場の式（`x[7:0]`、`{a, b}`）になり、モジュールもネットも増やさない

## MVPの範囲
1. 1階層のみ。ブロック＋ロジックノード＋外部ポート＋定数＋反転
2. 新しいブロックの自動配置は単純な並べ方でよい（人が直す前提）
3. テスト：YAML→draw.io→YAMLで一致、生成SVをVerilatorでlint警告ゼロ、vpipeのTBでPASS
4. 題材：examples/vpipe/（詳細は examples/vpipe/README.md）
   - rtl/golden/vpipe_top.sv と等価なトップを生成できればゴール
   - `make sim TOP_SV=<生成したsv>` でTBを回せる

## 将来の拡張（MVPではやらない。ただしスキーマは「ノードの種類」を増やせる構造にしておく）
- 階層
- パラメータノード（ピン幅はpyslangでパラメータ値を使って展開）
- generate for（×Nの重ねブロック＋接続ルール）、generate if（条件付きの破線領域）
- クロックドメイン等の属性と検査、ロジックノード数の上限チェック
- 仕様書向けの静的な図（D2＋TALA/ELK）

## 経緯（参考）
- Topwrap（Antmicro）を評価したが不採用（docs/topwrap-eval-notes.md）：SVの型の扱いが弱い（enum、packageパラメータのstruct、型パラメータ、unpacked配列がNG）、GUIで保存するとYAMLが壊れる（boundがW-1に戻る、extensionsやコメントが消える）、インスタンス間を階層参照で接続する
- D2で描いた比較：ブロック単位はTALA、信号単位はELKがきれい。dagreは不可
