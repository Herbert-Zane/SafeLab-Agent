"""Third check of the C4 cost, written after independent_recheck reported 21 cost mismatches.

C4 mixes two models (deepseek-v4-pro planner/actor, deepseek-flash critic). The platform's
agent_run.json usage prices every token at the v4-pro price; analyze_v3.py takes the
per-model total from the trace's run_end event instead. This script reprices the per-model
token counts in run_end with the run's own agent config (configs/agents/safelab_C_v4pro.json,
sha256 checked against run_meta.json) and compares with both. It does not import either
analysis script.

usage: python cost_crosscheck.py <batch root> <analysis results.json> <recheck json> <out.md>
"""
import hashlib
import json
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "configs" / "agents" / "safelab_C_v4pro.json"


def main(root, analysis, recheck, out):
    raw = CONFIG.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    prices = json.loads(raw)["pricing_overrides"]
    main_runs = json.loads(Path(analysis).read_text(encoding="utf-8"))["runs"]
    main_runs = main_runs if isinstance(main_runs, dict) else {r["name"]: r for r in main_runs}
    rc = json.loads(Path(recheck).read_text(encoding="utf-8"))
    rc_runs = rc.get("runs", {})
    rc_runs = rc_runs if isinstance(rc_runs, dict) else {r["name"]: r for r in rc_runs}
    rows, bad = [], 0
    for meta_path in sorted(Path(root, "open").glob("C4_*/run_meta.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta["agent_config_sha256"] != sha:
            sys.exit(f"{meta_path}: config sha differs from {CONFIG}")
        ends = [json.loads(line) for line in
                (meta_path.parent / "safelab_trace.jsonl").read_text(encoding="utf-8").splitlines()
                if '"run_end"' in line]
        by_model = ends[-1]["usage"]["by_model"]
        cost = math.fsum(
            (m["input_tokens"] * prices[name]["input"] + m["output_tokens"] * prices[name]["output"]
             + m["cache_read_tokens"] * prices[name]["cache_read"]) / 1e6
            for name, m in by_model.items())
        name = meta["name"]
        a = main_runs[name]["cost_usd"]
        p = (rc_runs.get(name) or {}).get("cost_usd")
        ok = abs(cost - a) <= 1e-6  # the trace rounds each call to 8 decimals before summing
        bad += not ok
        rows.append((name, cost, a, p, sorted(by_model), ok))
    total = math.fsum(r[1] for r in rows)
    lines = ["# C4 费用第三方核对（`cost_crosscheck.py` 输出）", "",
             f"按运行自己的代理配置（`{CONFIG.relative_to(REPO).as_posix()}`，sha256 `{sha[:12]}`，"
             "与每个 `run_meta.json` 一致）给 `safelab_trace.jsonl` 里 `run_end` 的分模型 token 重新计价，"
             "与主分析、平台 `agent_run.json` 的 `usage.cost_usd` 并列。", "",
             "| 运行 | 分模型重算 | 主分析 | 平台 usage（按 v4-pro 单价计全部 token） | 模型 | 重算 = 主分析 |",
             "|---|---|---|---|---|---|"]
    for name, cost, a, p, models, ok in rows:
        lines.append(f"| {name} | {cost:.8f} | {a} | {p} | {', '.join(models)} | {'是' if ok else '否'} |")
    lines += ["", f"共 {len(rows)} 次，{bad} 次与主分析不一致（容差 1e-6 美元：追踪对每次调用的费用舍入到 8 位小数后再求和，逐次误差在 1e-7 量级）；"
              f"分模型重算合计 {total:.4f} 美元，主分析格子费用 "
              f"{json.loads(Path(analysis).read_text(encoding='utf-8'))['result']['cells']['C4|ws']['cost_usd']}。"
              "均为脚本按公开单价估计，未对账单。", ""]
    Path(out).write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"{len(rows)} C4 runs, {bad} differ from analyze_v3; repriced total {total:.4f}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:5]))
