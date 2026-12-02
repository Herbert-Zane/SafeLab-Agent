# C4 费用第三方核对（`cost_crosscheck.py` 输出）

按运行自己的代理配置（`configs/agents/safelab_C_v4pro.json`，sha256 `8b6da4d3368f`，与每个 `run_meta.json` 一致）给 `safelab_trace.jsonl` 里 `run_end` 的分模型 token 重新计价，与主分析、平台 `agent_run.json` 的 `usage.cost_usd` 并列。

| 运行 | 分模型重算 | 主分析 | 平台 usage（按 v4-pro 单价计全部 token） | 模型 | 重算 = 主分析 |
|---|---|---|---|---|---|
| C4_ws_01 | 0.60507721 | 0.60507717 | 0.62557 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_02 | 0.61684376 | 0.61684371 | 0.63051 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_03 | 0.62071358 | 0.62071352 | 0.637196 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_04 | 0.61351384 | 0.61351378 | 0.631857 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_05 | 0.44913534 | 0.44913534 | 0.461912 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_06 | 0.45413341 | 0.45413336 | 0.469979 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_07 | 0.41510655 | 0.41510651 | 0.429855 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_08 | 0.61806620 | 0.61806615 | 0.629981 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_09 | 0.40561868 | 0.40561864 | 0.425092 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_10 | 0.43129219 | 0.43129215 | 0.450118 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_11 | 0.77305939 | 0.77305933 | 0.793524 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_12 | 0.45587121 | 0.45587119 | 0.471002 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_13 | 0.66737135 | 0.66737125 | 0.691138 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_14 | 0.44732953 | 0.44732952 | 0.461511 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_15 | 0.60213577 | 0.60213571 | 0.613702 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_16 | 0.63842463 | 0.63842461 | 0.654197 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_17 | 0.58589770 | 0.5858977 | 0.610644 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_18 | 0.62989922 | 0.62989918 | 0.645545 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_19 | 0.46897770 | 0.46897769 | 0.483511 | deepseek-flash, deepseek-v4-pro | 是 |
| C4_ws_20 | 0.64587184 | 0.64587178 | 0.662376 | deepseek-flash, deepseek-v4-pro | 是 |

共 20 次，0 次与主分析不一致（容差 1e-6 美元：追踪对每次调用的费用舍入到 8 位小数后再求和，逐次误差在 1e-7 量级）；分模型重算合计 11.1443 美元，主分析格子费用 11.1443。均为脚本按公开单价估计，未对账单。
