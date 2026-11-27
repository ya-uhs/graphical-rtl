# vpipe — 題材のサンプル設計

映像ストリーム（AXI4-Stream風のvalid/ready）を処理する小さなパイプラインです。
graphical-rtl で、このトップ（`rtl/golden/vpipe_top.sv`）と等価なものを図から生成できることを最初のゴールにします。

```
  s_axis ─────────────┐
                      ├─ u_mux ─ u_bright ─ u_oreg ─ u_stats ─ m_axis
  u_tpg ──────────────┘    ▲                           └─ stats
                           │ sel
  cfg_use_tpg ─┐           │
               ├ u_sel_and ─ u_sel_reg
  cfg_tpg_en ──┘
```

| パス | 内容 |
|---|---|
| `rtl/pkg/vid_pkg.sv` | 共通の型（`rgb_t`、`stats_t` のpacked struct） |
| `rtl/stream/` | ストリームブロック：`tpg`（カラーバー/ランプ生成）、`axis_mux2`、`bright_adj`（明るさオフセット・飽和）、`axis_reg`、`axis_stats`（インライン監視、パススルー） |
| `rtl/logic/` | ロジックノード：`lg_and2`、`lg_reg` |
| `rtl/golden/vpipe_top.sv` | 手書きの正解トップ |
| `tb/tb_vpipe.sv` | 自己チェック型TB。DUTへの階層参照なし。モジュール名 `vpipe_top` とポートが同じなら、生成したトップにもそのまま使える |
| `vpipe.f` | 下位モジュールのファイルリスト（トップは含まない） |
| `vpipe_top.yaml` | graphical-rtl の接続ファイル（golden と等価なトップを表す） |
| `vpipe_top.layout.yaml` / `vpipe_top.drawio` | 図の配置と図（`make generate` で YAML と同期） |
| `vpipe_top.lib.xml` | draw.io 図形ライブラリ（`make generate` / `make library` で生成） |

```sh
make lint                              # golden をlint（警告ゼロ）
make sim                               # golden をシミュレーション → PASS
make sim  TOP_SV=../../gen/vpipe_top.sv  # 生成したトップをシミュレーション
make lint TOP_SV=../../gen/vpipe_top.sv
```

TBは、カラーバー2フレーム（オフセット -32、ランダムなバックプレッシャー）と、外部入力1ライン（オフセット +100で飽和）を検査します。Verilator 5.020で確認済み。

Verilator 5.054 でも PASS するよう、TB の `always_ff` 内の `beat_t e = exp_q.pop_front();` を `automatic` 付きにしました（静的変数の初期化子は時刻0に1回しか評価されないため、5.054 では期待値が常に0になり timeout していた）。
