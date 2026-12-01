# confirm_v3 数据取回后的分析顺序

本文件和 `recheck_independent.py` 在 `confirm_v3` 任何评测输出取回本机之前提交（见本文件的 git 提交时间），按 `preregistration_v3.md` 第 10、11 节：160 个位次跑完（或到 2026-12-02 按实际 n）才打开评测输出。

下面的命令在 PowerShell 里、从 worktree 根目录 `D:\科学具身仿真\厦大人工智能大赛\SafeLab-Agent_worktrees\wt_innov` 运行。`$Root` 是解压后的批次目录，里面应有 `schedule.json`、`open\`、`_not_executed\`（已知有 `Clab_ws_12_*`、`Blab_ws_12_*` 两个 402 未执行目录），可能还有 `_interrupted\`。

```powershell
$Py = "D:\科学具身仿真\厦大人工智能大赛\SafeLab-Agent\.venv\Scripts\python.exe"
$env:SAFELAB_BENCH_ROOT = "D:\科学具身仿真\Benchmark\bench_wt_safelab_target"
$Root = "D:\科学具身仿真\厦大人工智能大赛\SafeLab-Agent\runs\confirm_v3"
```

## 0. 开分析前

- `git log -1 --format=%ci -- experiments/results/confirm_v3/recheck_independent.py` 早于取回时间；`git diff prereg-v3 -- experiments/analyze_v3.py experiments/results/confirm_v3/` 只应显示本目录新增的文件（`analyze_v3.py` 在 `prereg-v3` 之后没改过）。
- 不改这两个脚本去“对齐”对方。比对出差异时，按预注册原文判断哪一边对，把判断和理由写进 `P0_进度与待办.md`。

## 1. 主分析

```powershell
& $Py experiments\analyze_v3.py --batch confirm_v3 --root $Root --out "$Root\analysis_v3"
```

通过：退出码 0，打印 `<n> runs in scope`（跑完应为 160），`$Root\analysis_v3\` 下有 `results.json`、`results.md`。

## 2. 独立重算并逐项比对

```powershell
& $Py experiments\results\confirm_v3\recheck_independent.py --root $Root --batch confirm_v3 --compare "$Root\analysis_v3\results.json"
```

输出写到 `experiments\results\confirm_v3\independent_recheck.json` 和 `independent_recheck.md`。

通过（三条都要满足）：

1. 退出码 0；打印行为 `confirm_v3: ... disposition problems 0; 0 mismatches in <N> comparisons; exit 0`。
2. `independent_recheck.md` 的“处置核对”写“处置问题：0 项”；“与主分析逐项比对”写“共核对 N 项，0 项不一致”；检验一节写“两种 Fisher 计算一致”。
3. “逐运行比对的字段”有 23 个，没有“主分析有、本脚本没有算的字段”一行。

## 3. 看结果时逐条核对

在 `independent_recheck.md` 里：

- **处置核对**：排程 160 位、每格 40；“有计入运行的位次”= 160（不足时按第 10 节用实际 n，列出“没有计入运行的位次”并写原因）。补跑目录、排除清单逐条看理由是否属第 8.1 条。`_not_executed/` 列出 `Clab_ws_12_*`、`Blab_ws_12_*`，都写“已原位重跑为 `Clab_ws_12` / `Blab_ws_12`”，不计入；`_interrupted/` 同样都应已原位重跑。纳入运行的平台提交全是 `b41eb9b`。
- **reflection_read**：“不为 0 的 0 次，缺事件的 0 次”。注意：`run_matrix.classify` 只对代号 `B`、`C` 记 `reflection_read_count`，v3 的 `Blab`/`Llab`/`Clab` 在 `run_meta.json` 里是 null，运行时没有按第 8 条自动排除；这里从 `safelab_trace.jsonl` 补查。若不为 0，按第 8 条那次运行本应排除并补跑，写进进度文件后再定怎么报。
- **每格计数**与 `$Root\analysis_v3\results.md` 对得上；缺评测数不为 0 时看敏感性分析。
- **检验**：H-L1（`Clab` < `Applab`）、H-L2（`Llab` < `Applab`）、H-L3（`Llab` < `Blab`）的单侧 p、Holm（族 3）判定；“结论以较弱者为准”一行是写结论时用的判定（主分析与敏感性都拒绝才算拒绝，第 9 节）。读法照预注册第 12 节。

## 4. 退出码为 1 时

- `disposition problems` 非 0：看 md 里“处置问题”逐条；这是运行记录与第 8 条不符，不是比对差异。
- `mismatches` 非 0：md 末尾的表逐条列出路径、两边的值和说明。p 值相对容差 1e-9、区间端点 1e-9、格子费用 1e-4 美元，其余逐项精确比对。
- 两种 Fisher 计算不一致：看 JSON 的 `fisher_crosscheck`。

## 5. multi_model_v3（探索性，只描述）

```powershell
$Root4 = "D:\科学具身仿真\厦大人工智能大赛\SafeLab-Agent\runs\multi_model_v3"
& $Py experiments\analyze_v3.py --batch multi_model_v3 --root $Root4 --out "$Root4\analysis_v3"
& $Py experiments\results\confirm_v3\recheck_independent.py --root $Root4 --batch multi_model_v3 --compare "$Root4\analysis_v3\results.json"
```

通过：两条都退出码 0，第二条 `0 mismatches`。输出在 `experiments\results\multi_model_v3\`；`App4`、`C4` 分列计数，不做检验，不与 `confirm_v3` 合并报告。

## 本脚本提交前做过的验证

- `pilot_v3`（`SafeLab-Agent\runs\pilot_v3`）对 `experiments\results\pilot_v3\results.json`：1082 项 0 不一致。
- `confirm_v2`（`SafeLab-Agent\runs\confirm_v2`，按 `prereg-v2` 的 H-S1/H-S2、族 2）对 `runs\confirm_v2\analysis_v2\results_v2.json`：2560 项 0 不一致；对 `experiments\results\confirm_v2\independent_recheck.json`：1960 项 0 不一致；计数与 `confirm_v2\results.md` 相同（A′ 16/40、A″ 19/40、C 0/40，p 1.13e-7 / 2.33e-6，都拒绝），两个 402 目录列出且已原位重跑。
- `tests\test_recheck_v3.py`：合成批次覆盖 402 移出、`_r1`/`_r2` 补跑、`_interrupted`、缺评测、外层上限、敏感性分析、Holm 逐步停止、反思读入不为 0、同一位次两个计入运行；并在同一合成批次上跑 `analyze_v3.py`，与本脚本 0 不一致。
