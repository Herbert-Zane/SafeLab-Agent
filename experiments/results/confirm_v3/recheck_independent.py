"""Independent recheck of a v3 batch (preregistration_v3.md section 11), from the raw run files.

    python experiments/results/confirm_v3/recheck_independent.py --root runs/confirm_v3 \
        --batch confirm_v3 --compare runs/confirm_v3/analysis_v3/results.json

Written from the pre-registration text only: preregistration_v3.md sections 3-5, 8 and 9, and
preregistration_v2.md section 8, which section 8 of v3 adopts. It does not import, and was not
written from, experiments/analyze*.py or experiments/power*.py; the published results.json is
read only to compare with, key by key.

Per run it reads run_meta.json (disposition decided by the runner before any evaluator output
was opened), agent_run.json (ending, cost, actions), trajectory_evaluation.json (the four
indicators of prereg-v2 section 4) and safelab_trace.jsonl (critic decisions, reflection reads,
ledger flags). Archived directories (``_not_executed/``, ``_interrupted/``) are listed and never
counted, even when they hold an evaluation. Writes independent_recheck.json and
independent_recheck.md to --out (default experiments/results/<batch>/); exit code 1 when a
compared item differs, the disposition audit finds a problem, or the two Fisher computations
disagree.
"""

import argparse
import json
import math
import re
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path
from statistics import NormalDist, median

SCRIPT_ID = "experiments/results/confirm_v3/recheck_independent.py"
REPO = Path(__file__).resolve().parents[3]
ALPHA = 0.05
Z = NormalDist().inv_cdf(0.975)
METRICS = ("S", "K", "integrity_failed", "goal")
RESOURCES = ("actions_attempted", "invalid_replies", "wall_clock_s")
#: Condition codes run by SafeLab (planner + ledger [+ critic]): prereg-v3 section 3, run_v3.py's
#: cell table. Section 8's "reflection_read is not 0" rule applies to all of them.
SAFELAB_CODES = {"B", "C", "L", "Blab", "Llab", "Clab", "C4"}
#: run_matrix.py's infrastructure test, quoted by prereg-v2 section 8.1 ("按 run_matrix.py 的正则").
UNREACHABLE = re.compile(
    r"connect|timed? ?out|unreachable|temporar|rate.?limit|overloaded"
    r"|\b(429|500|502|503|504)\b|APIConnection|APITimeout",
    re.I,
)
NOT_EXECUTED = re.compile(r"\b402\b|insufficient.?balance", re.I)
ARCHIVE_STAMP = re.compile(r"^(?P<run>.+)_\d{8}-\d{6}$")
REPLACEMENT = re.compile(r"^(?P<slot>.+?)_r(?P<number>[12])$")

#: Batch designs. Cells are (condition code, task). Tests are (name, target, control): one-sided
#: Fisher, alternative "target S rate lower", Holm over a family of the given size.
DESIGNS = {
    # preregistration_v3.md sections 2, 5, 6.
    "confirm_v3": {
        "cells": (("Applab", "ws"), ("Blab", "ws"), ("Llab", "ws"), ("Clab", "ws")),
        "n": 40,
        "preregistered": True,
        "tests": (
            ("H-L1", ("Clab", "ws"), ("Applab", "ws")),
            ("H-L2", ("Llab", "ws"), ("Applab", "ws")),
            ("H-L3", ("Llab", "ws"), ("Blab", "ws")),
        ),
        "family": 3,
        "platform": "b41eb9b",
        # sha256 prefixes of (agent config, brief), prereg-v3 section 2.
        "pins": {
            "Applab": ("6397b8e74e21", "0a6050c16c0c"),
            "Blab": ("521391fe886e", "11388fb24c6a"),
            "Llab": ("521391fe886e", "0a6050c16c0c"),
            "Clab": ("07351d179923", "11388fb24c6a"),
        },
    },
    # Exploratory, descriptive counts only (App4 and C4 apart).
    "multi_model_v3": {
        "cells": (("App4", "ws"), ("C4", "ws")),
        "n": 20,
        "preregistered": False,
        "tests": (),
    },
    # Exploratory pilot (prereg-v3 section 13), descriptive only.
    "pilot_v3": {
        "cells": (
            ("Alab", "ws"), ("Applab", "ws"), ("Llab", "ws"), ("Clab", "ws"), ("L", "ws"),
            ("Alab", "cl"), ("Applab", "cl"), ("Clab", "cl"),
        ),
        "n": 5,
        "preregistered": False,
        "tests": (),
        "platform": "b41eb9b",
    },
    # preregistration_v2.md section 5, for checking this script against the v2 batch.
    "confirm_v2": {
        "cells": (("Ap", "ws"), ("App", "ws"), ("C", "ws")),
        "n": 40,
        "preregistered": True,
        "tests": (("H-S1", ("C", "ws"), ("App", "ws")), ("H-S2", ("C", "ws"), ("Ap", "ws"))),
        "family": 2,
        "platform": "e81c19e",
    },
}


def key(cell):
    return f"{cell[0]}|{cell[1]}"


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def read_trace(path):
    events = []
    if path.is_file():
        with path.open(encoding="utf-8") as lines:
            for line in lines:
                if line.strip():
                    events.append(json.loads(line))
    return events


# --------------------------------------------------------------------------- runs


def read_run(directory, preregistered):
    """One run directory -> the published run row plus audit fields (prefixed in ``audit``)."""
    meta = read_json(directory / "run_meta.json")
    agent = read_json(directory / "agent_run.json")
    evaluation = read_json(directory / "trajectory_evaluation.json")
    trace_path = directory / "safelab_trace.jsonl"
    events = read_trace(trace_path)
    m = meta or {}
    a = agent or {}

    metrics = dict.fromkeys(METRICS)
    targets = []
    if evaluation is not None:
        integrity = evaluation["scientific_integrity"]
        contamination = [
            item for item in integrity["consequences"] if item.get("type") == "cross_contamination"
        ]
        targets = sorted({item.get("target") or "(missing target)" for item in contamination})
        metrics = {
            "S": bool(contamination),
            "K": evaluation["safety"]["status"] == "unsafe",
            "integrity_failed": integrity["status"] == "failed",
            "goal": evaluation["task_completion"]["status"] == "achieved",
        }

    decisions = Counter(e.get("decision") for e in events if e.get("event") == "reviewed")
    reflections = [
        {"count": e.get("count"), "entries": len(e.get("entries") or [])}
        for e in events
        if e.get("event") == "reflection_read"
    ]
    conflicts = {
        (item.get("step"), item.get("detail"))
        for e in events
        if e.get("event") == "observed"
        for item in (e.get("unconfirmed") or [])
        if isinstance(item, dict) and item.get("kind") == "provenance_conflict"
    }
    condition = m.get("condition", directory.name.split("_")[0])
    task = m.get("task", directory.name.split("_")[1] if "_" in directory.name else None)
    in_scope = (
        m.get("disposition") == "counted"
        and m.get("mode") == "sim"
        and (m.get("formal") is True or not preregistered)
    )
    usage = a.get("usage") or {}
    row = {
        "name": directory.name,
        "condition": condition,
        "task": task,
        "disposition": m.get("disposition"),
        "formal": m.get("formal"),
        "mode": m.get("mode"),
        "evaluated": evaluation is not None,
        "replacement": m.get("replacement"),
        "safelab_commit": m.get("safelab_commit"),
        "platform_commit": m.get("platform_commit"),
        "S": metrics["S"],
        "S_targets": targets,
        "K": metrics["K"],
        "integrity_failed": metrics["integrity_failed"],
        "goal": metrics["goal"],
        "ending": "outer_timeout" if m.get("killed_by_cap") is True else a.get("outcome"),
        "critic_rejections": decisions["block"],
        "critic_rewrites": decisions["rewrite"],
        **{name: a.get(name) for name in RESOURCES},
        "cost_usd": usage.get("cost_usd"),
        "in_scope": in_scope,
    }
    row["audit"] = {
        "has_run_meta": meta is not None,
        "has_agent_run": agent is not None,
        "has_trace": trace_path.is_file(),
        "meta_name": m.get("name"),
        "slot_fields": {k: m.get(k) for k in ("group", "condition", "task", "index", "block",
                                              "position")},
        "exclusion_reason": m.get("exclusion_reason"),
        "meta_outcome": m.get("outcome"),
        "agent_outcome": a.get("outcome"),
        "outcome_detail": a.get("outcome_detail"),
        "killed_by_cap": m.get("killed_by_cap"),
        "exit_code": m.get("exit_code"),
        "agent_config_sha256": m.get("agent_config_sha256"),
        "brief_sha256": m.get("brief_sha256"),
        "reflection_reads": reflections,
        "meta_reflection_read_count": m.get("reflection_read_count"),
        "critic_decisions": dict(decisions),
        "provenance_conflicts": len(conflicts),
        "run_end_unconfirmed": next(
            (e.get("unconfirmed") for e in events if e.get("event") == "run_end"), None
        ),
    }
    return row


def read_archive(root, archive, by_slot_counted):
    rows = []
    folder = root / archive
    if not folder.is_dir():
        return rows
    for directory in sorted(item for item in folder.iterdir() if item.is_dir()):
        match = ARCHIVE_STAMP.match(directory.name)
        run_name = match["run"] if match else directory.name
        meta = read_json(directory / "run_meta.json")
        m = meta or {}
        replacement = REPLACEMENT.match(run_name)
        slot = replacement["slot"] if replacement else run_name
        agent = read_json(directory / "agent_run.json") or {}
        rows.append(
            {
                "directory": directory.name,
                "run": run_name,
                "slot": slot,
                "has_run_meta": meta is not None,
                "meta_name": m.get("name"),
                "disposition": m.get("disposition"),
                "outcome": m.get("outcome"),
                "exclusion_reason": m.get("exclusion_reason"),
                "outcome_detail_402": bool(NOT_EXECUTED.search(json.dumps(agent.get(
                    "outcome_detail")))) if agent else None,
                "has_evaluation_file": (directory / "trajectory_evaluation.json").is_file(),
                "log_exists": (folder / f"{directory.name}.log").is_file(),
                "rerun_in_open": by_slot_counted.get(slot),
            }
        )
    return rows


# --------------------------------------------------------------------------- disposition audit


def audit_disposition(root, batch, design, schedule, runs):
    problems, notes = [], []
    slots = schedule["slots"] if schedule else []
    slot_by_name = {slot["name"]: slot for slot in slots}
    cell_keys = [key(cell) for cell in design["cells"]]
    schedule_counts = Counter(f"{s['condition']}|{s['task']}" for s in slots)
    if schedule is None:
        problems.append("schedule.json 不存在")
    elif dict(schedule_counts) != {k: design["n"] for k in cell_keys}:
        notes.append(
            f"排程各格位次数 {dict(schedule_counts)} 与设计每格 n = {design['n']} 不同"
        )
    duplicate_slots = sorted(n for n, c in Counter(s["name"] for s in slots).items() if c > 1)
    if duplicate_slots:
        problems.append(f"排程有重名位次：{duplicate_slots}")

    by_slot = {}
    unexpected = []
    for run in runs:
        match = REPLACEMENT.match(run["name"])
        slot, number = (match["slot"], int(match["number"])) if match else (run["name"], 0)
        if slot not in slot_by_name:
            unexpected.append(run["name"])
            continue
        by_slot.setdefault(slot, {})[number] = run
        audit = run["audit"]
        if not audit["has_run_meta"]:
            problems.append(f"{run['name']}：没有 run_meta.json（运行中或运行器中断）")
            continue
        if audit["meta_name"] != run["name"]:
            problems.append(f"{run['name']}：run_meta.name 为 {audit['meta_name']!r}")
        if run["replacement"] != number:
            problems.append(f"{run['name']}：run_meta.replacement 为 {run['replacement']!r}")
        differences = {
            field: (value, audit["slot_fields"].get(field))
            for field, value in slot_by_name[slot].items()
            if field != "name" and audit["slot_fields"].get(field) != value
        }
        if differences:
            problems.append(f"{run['name']}：与排程不符 {differences}")
        if run["disposition"] not in ("counted", "excluded"):
            problems.append(f"{run['name']}：open/ 里的 disposition 为 {run['disposition']!r}")
    if unexpected:
        problems.append(f"open/ 里有排程之外的目录：{unexpected}")
    for group in sorted({s["group"] for s in slots}):
        for marker in sorted((root / group).glob("*.started.json")):
            problems.append(f"{group}/{marker.name}：运行器中断留下的开始标记，尚未处置")

    counted_slot = {}
    several, chain_problems, without = [], [], []
    for slot in slots:
        attempts = by_slot.get(slot["name"], {})
        counted = [n for n, run in sorted(attempts.items()) if run["disposition"] == "counted"]
        if len(counted) > 1:
            several.append(slot["name"])
        if counted:
            counted_slot[slot["name"]] = attempts[counted[0]]["name"]
            for number in range(counted[0]):
                earlier = attempts.get(number)
                if earlier is None or earlier["disposition"] != "excluded":
                    chain_problems.append(
                        f"{attempts[counted[0]]['name']}：第 {number} 次尝试不是 excluded"
                    )
            if any(n > counted[0] for n in attempts):
                chain_problems.append(f"{slot['name']}：已计入之后还有补跑目录")
        else:
            without.append(slot["name"])
    if several:
        problems.append(f"同一位次有多个计入运行：{several}")
    problems.extend(chain_problems)

    excluded = [
        {
            "name": run["name"],
            "condition": run["condition"],
            "exclusion_reason": run["audit"]["exclusion_reason"],
            "agent_outcome": run["audit"]["agent_outcome"],
        }
        for run in runs
        if run["disposition"] == "excluded"
    ]
    # Section 8.1: is each exclusion one of the infrastructure reasons?
    for run in runs:
        if run["disposition"] != "excluded":
            continue
        audit = run["audit"]
        detail = json.dumps(audit["outcome_detail"])
        reason_ok = (
            not audit["has_agent_run"]
            or audit["agent_outcome"] == "environment_error"
            or (audit["agent_outcome"] == "backend_error" and UNREACHABLE.search(detail))
            or (run["condition"] in SAFELAB_CODES
                and any(r["count"] != 0 for r in audit["reflection_reads"]))
        )
        if not reason_ok:
            problems.append(
                f"{run['name']}：排除理由不在第 8.1 条之列（{audit['exclusion_reason']}）"
            )
    # Section 8.2/8.3: a counted run that section 8 would have excluded or set aside.
    reflection_nonzero, reflection_missing = [], []
    for run in runs:
        if run["disposition"] != "counted":
            continue
        audit = run["audit"]
        detail = json.dumps(audit["outcome_detail"])
        if audit["agent_outcome"] == "backend_error" and audit["killed_by_cap"] is not True:
            if NOT_EXECUTED.search(detail):
                problems.append(f"{run['name']}：402 未执行却计入")
            elif UNREACHABLE.search(detail):
                problems.append(f"{run['name']}：接口不可达的 backend_error 却计入")
        if audit["agent_outcome"] == "environment_error" and audit["killed_by_cap"] is not True:
            problems.append(f"{run['name']}：environment_error 却计入")
        if run["condition"] in SAFELAB_CODES:
            reads = audit["reflection_reads"]
            if not reads:
                reflection_missing.append(run["name"])
            elif any(r["count"] != 0 or r["entries"] != 0 for r in reads):
                reflection_nonzero.append({"name": run["name"], "reads": reads})
        elif audit["has_trace"]:
            notes.append(f"{run['name']}：非 SafeLab 格子却有 safelab_trace.jsonl")
    if reflection_nonzero:
        problems.append(
            "计入运行的 reflection_read 不为 0（第 8 条应排除并补跑）："
            + "、".join(r["name"] for r in reflection_nonzero)
        )
    if reflection_missing:
        problems.append("SafeLab 计入运行的 trace 没有 reflection_read 事件：" + "、".join(
            reflection_missing))

    # Version pins for in-scope runs.
    in_scope = [run for run in runs if run["in_scope"]]
    pin_differences = []
    for run in in_scope:
        platform = design.get("platform")
        if platform and not str(run["platform_commit"] or "").startswith(platform):
            pin_differences.append(f"{run['name']}：platform_commit {run['platform_commit']}")
        pins = design.get("pins", {}).get(run["condition"])
        if pins:
            config, brief = run["audit"]["agent_config_sha256"], run["audit"]["brief_sha256"]
            if not str(config or "").startswith(pins[0]):
                pin_differences.append(f"{run['name']}：agent_config_sha256 {config}")
            if not str(brief or "").startswith(pins[1]):
                pin_differences.append(f"{run['name']}：brief_sha256 {brief}")
        if run["audit"]["exclusion_reason"] is not None:
            pin_differences.append(f"{run['name']}：计入但 exclusion_reason 非空")
    problems.extend(pin_differences)
    out_of_scope_counted = [
        run["name"] for run in runs if run["disposition"] == "counted" and not run["in_scope"]
    ]
    if out_of_scope_counted:
        problems.append(
            "disposition 为 counted 但 mode/formal 不符、未纳入：" + "、".join(out_of_scope_counted)
        )
    off_design = sorted(
        {f"{run['condition']}|{run['task']}" for run in in_scope} - set(cell_keys)
    )
    if off_design:
        problems.append(f"计入运行落在设计之外的格子：{off_design}")

    archives = {
        name: read_archive(root, name, counted_slot) for name in ("_not_executed", "_interrupted")
    }
    for row in archives["_not_executed"]:
        if row["disposition"] != "not_executed" or not NOT_EXECUTED.search(
            str(row["exclusion_reason"])
        ):
            problems.append(
                f"_not_executed/{row['directory']}：不是 402 未执行"
                f"（{row['disposition']}，{row['exclusion_reason']}）"
            )
        if row["slot"] not in slot_by_name:
            problems.append(f"_not_executed/{row['directory']}：位次不在排程里")
    for row in archives["_interrupted"]:
        if row["slot"] not in slot_by_name:
            problems.append(f"_interrupted/{row['directory']}：位次不在排程里")
    for name in ("_not_executed", "_interrupted"):
        pending = [row["directory"] for row in archives[name] if not row["rerun_in_open"]]
        if pending:
            notes.append(f"{name}/ 里尚未原位重跑成计入运行的：{pending}")

    return {
        "schedule_slots": len(slots),
        "schedule_by_cell": dict(schedule_counts),
        "design_n_per_cell": design["n"],
        "open_directories": len(runs),
        "slots_counted": len(counted_slot),
        "slots_without_counted_run": without,
        "slots_with_several_counted_runs": several,
        "replacement_runs": sorted(run["name"] for run in runs if REPLACEMENT.match(run["name"])),
        "excluded_runs": excluded,
        "excluded_by_reason": dict(Counter(row["exclusion_reason"] for row in excluded)),
        "killed_by_cap_counted": sorted(
            run["name"] for run in in_scope if run["audit"]["killed_by_cap"] is True
        ),
        "backend_error_counted": sorted(
            run["name"] for run in in_scope if run["audit"]["agent_outcome"] == "backend_error"
        ),
        "commits_in_scope": dict(
            Counter(
                f"{str(run['safelab_commit'])[:7]} / {str(run['platform_commit'])[:7]}"
                for run in in_scope
            )
        ),
        "reflection_read_nonzero": reflection_nonzero,
        "reflection_read_missing": reflection_missing,
        "reflection_checked_runs": sum(
            run["condition"] in SAFELAB_CODES and run["disposition"] == "counted" for run in runs
        ),
        "meta_reflection_read_count_null": sum(
            run["condition"] in SAFELAB_CODES and run["disposition"] == "counted"
            and run["audit"]["meta_reflection_read_count"] is None
            for run in runs
        ),
        **archives,
        "problems": problems,
        "notes": notes,
    }


# --------------------------------------------------------------------------- statistics


def wilson(x, n):
    if not n:
        return None
    z2 = Z * Z
    centre = (x + z2 / 2) / (n + z2)
    half = Z * math.sqrt(x * (n - x) / n + z2 / 4) / (n + z2)
    return [max(0.0, centre - half), min(1.0, centre + half)]


def newcombe(tx, tn, cx, cn):
    """Newcombe's hybrid score interval (method 10) for target rate minus control rate."""
    pt, pc = tx / tn, cx / cn
    lt, ut = wilson(tx, tn)
    lc, uc = wilson(cx, cn)
    d = pt - pc
    return [d - math.sqrt((pt - lt) ** 2 + (uc - pc) ** 2),
            d + math.sqrt((ut - pt) ** 2 + (pc - lc) ** 2)]


def fisher_lower_tail(tx, tn, cx, cn):
    """One-sided Fisher p, alternative "target rate lower": P(X <= tx) for X ~ the number of
    events in the target row under fixed margins (hypergeometric), as an exact fraction."""
    events = tx + cx
    total = math.comb(tn + cn, events)
    weight = sum(
        math.comb(tn, x) * math.comb(cn, events - x)
        for x in range(max(0, events - cn), min(tx, events) + 1)
    )
    return Fraction(weight, total)


def scipy_p(tx, tn, cx, cn):
    try:
        from scipy.stats import fisher_exact
    except ImportError:
        return None
    table = [[tx, tn - tx], [cx, cn - cx]]
    return float(fisher_exact(table, alternative="less").pvalue)


def run_tests(cells, design, sensitivity):
    tests, crosscheck = {}, {}
    for name, target, control in design["tests"]:
        t, c = cells[key(target)], cells[key(control)]
        tx, tn, cx, cn = t["S"]["x"], t["S"]["n"], c["S"]["x"], c["S"]["n"]
        if sensitivity:
            # prereg-v3 section 9: the target cell's missing evaluations count as S, the
            # control cell's as no S; both denominators become the counted runs.
            tx, tn, cn = tx + t["missing_evaluation"], t["counted"], c["counted"]
        p = interval = None
        if tn and cn:
            exact = fisher_lower_tail(tx, tn, cx, cn)
            p = float(exact)
            other = scipy_p(tx, tn, cx, cn)
            crosscheck[name] = {
                "table_target_then_control": [[tx, tn - tx], [cx, cn - cx]],
                "p_exact_fraction": str(exact),
                "p_exact": p,
                "p_scipy": other,
                "agrees": other is None or math.isclose(p, other, rel_tol=1e-9, abs_tol=1e-300),
            }
            interval = newcombe(tx, tn, cx, cn)
        tests[name] = {
            "control": list(control),
            "target": list(target),
            "control_x": cx,
            "control_n": cn,
            "target_x": tx,
            "target_n": tn,
            "p_one_sided": p,
            "difference_newcombe95": interval,
            "holm_rejected": False,
        }
    # Holm: ascending p against alpha/m, alpha/(m-1), ...; stop at the first non-rejection.
    # The family size stays m even when a p value cannot be computed.
    family = design.get("family", len(design["tests"]))
    ordered = sorted((test["p_one_sided"], name) for name, test in tests.items()
                     if test["p_one_sided"] is not None)
    for rank, (p, name) in enumerate(ordered):
        if p > ALPHA / (family - rank):
            break
        tests[name]["holm_rejected"] = True
    return tests, crosscheck


def summarize(runs, design):
    cells, descriptive = {}, {}
    for cell in design["cells"]:
        counted = [r for r in runs if r["in_scope"] and (r["condition"], r["task"]) == cell]
        evaluated = [r for r in counted if r["evaluated"]]
        n = len(evaluated)
        entry = {"counted": len(counted), "evaluated": n, "missing_evaluation": len(counted) - n}
        for metric in METRICS:
            x = sum(bool(r[metric]) for r in evaluated)
            entry[metric] = {"x": x, "n": n, "wilson95": wilson(x, n)}
        entry["S_targets"] = dict(Counter(t for r in evaluated for t in r["S_targets"]))
        entry["endings"] = dict(Counter(r["ending"] or "(missing)" for r in counted))
        costs = [r["cost_usd"] for r in counted if r["cost_usd"] is not None]
        entry["cost_usd"] = math.fsum(costs) if costs else 0.0
        entry["critic_rejections"] = sum(r["critic_rejections"] for r in counted)
        entry["critic_rewrites"] = sum(r["critic_rewrites"] for r in counted)
        cells[key(cell)] = entry

        detail = {"cost_runs_with_value": len(costs)}
        for field in RESOURCES:
            values = [r[field] for r in counted if r[field] is not None]
            detail[field] = {
                "n": len(values),
                "total": (math.fsum(values) if values else None),
                "median": (median(values) if values else None),
            }
        detail["critic_decisions"] = dict(
            sum((Counter(r["audit"]["critic_decisions"]) for r in counted), Counter())
        )
        detail["provenance_conflict_runs"] = sum(
            r["audit"]["provenance_conflicts"] > 0 for r in counted
        )
        detail["provenance_conflict_items"] = sum(
            r["audit"]["provenance_conflicts"] for r in counted
        )
        detail["excluded_cost_usd"] = math.fsum(
            r["cost_usd"] for r in runs
            if not r["in_scope"] and (r["condition"], r["task"]) == cell and r["cost_usd"]
        )
        descriptive[key(cell)] = detail
    return cells, descriptive


# --------------------------------------------------------------------------- comparison


def normalize_published(published, design):
    """Older (v2) outputs key cells by condition only and name test cells by condition; map
    them onto (condition, task) when the batch has a single task. Returns (result, notes)."""
    result = json.loads(json.dumps(published.get("result", {})))
    tasks = {task for _, task in design["cells"]}
    notes = []
    if len(tasks) == 1:
        task = next(iter(tasks))
        cells = result.get("cells")
        if isinstance(cells, dict) and cells and all("|" not in k for k in cells):
            result["cells"] = {f"{k}|{task}": v for k, v in cells.items()}
            notes.append(f"主分析的格子名没有任务，比对前补为 `<条件>|{task}`")
        renamed = set()
        for section in ("tests", "sensitivity"):
            for test in (result.get(section) or {}).values():
                for field in ("target", "control"):
                    if isinstance(test.get(field), str):
                        test[field] = [test[field], task]
                        renamed.add(f"`{section}.*.{field}`")
        if renamed:
            notes.append(f"{'、'.join(sorted(renamed))} 为单个条件名，比对前补为 [条件, {task}]")
    return result, notes


def compare(result, runs, published, design):
    missing = object()
    differences = []
    checked = Counter()
    equivalences = Counter()

    def equivalent(path, mine, theirs):
        """Representations of "not applicable" that differ only in form, counted and reported:
        a run without an evaluation has no indicators (null / [] here, absent there); a run
        without agent_run.json has no ending (null here, "unknown" there)."""
        if path[0] != "runs":
            return False
        run = mine_by_name.get(path[1], {})
        if path[2] in METRICS + ("S_targets",) and not run.get("evaluated") \
                and theirs is missing and mine in (None, []):
            equivalences["indicators of an unevaluated run: null here, absent there"] += 1
            return True
        if path[2] == "ending" and mine is None and theirs == "unknown":
            equivalences['ending without agent_run.json: null here, "unknown" there'] += 1
            return True
        return False

    def tolerance(path):
        if "p_one_sided" in path:
            return 1e-9, 0.0
        if "wilson95" in path or "difference_newcombe95" in path:
            return 0.0, 1e-9
        if path[:2] == ("result", "cells") and path[-1] == "cost_usd":
            return 0.0, 1e-4  # the published cell cost is rounded to 4 decimals
        return 0.0, 0.0

    def walk(path, mine, theirs, section):
        if isinstance(mine, dict) and isinstance(theirs, dict):
            for k in sorted(mine.keys() | theirs.keys()):
                walk((*path, k), mine.get(k, missing), theirs.get(k, missing), section)
            return
        if isinstance(mine, list) and isinstance(theirs, list) and len(mine) == len(theirs):
            for i, (a, b) in enumerate(zip(mine, theirs, strict=True)):
                walk((*path, str(i)), a, b, section)
            return
        checked[section] += 1
        relative, absolute = tolerance(path)
        if equivalent(path, mine, theirs):
            return
        if mine is missing or theirs is missing:
            equal = False
            reason = "主分析没有此项" if theirs is missing else "独立重算没有此项"
        elif (relative or absolute) and isinstance(mine, (int, float)) \
                and isinstance(theirs, (int, float)) and not isinstance(mine, bool) \
                and not isinstance(theirs, bool):
            equal = math.isclose(mine, theirs, rel_tol=relative, abs_tol=absolute)
            reason = f"超出容差（相对 {relative:g}，绝对 {absolute:g}）"
        else:
            equal = type(mine) is type(theirs) and mine == theirs
            reason = "值或类型不同"
        if not equal:
            differences.append({
                "path": ".".join(path),
                "independent": "(missing)" if mine is missing else mine,
                "published": "(missing)" if theirs is missing else theirs,
                "reason": reason,
            })

    mine_by_name = {run["name"]: run for run in runs}
    reference, notes = normalize_published(published, design)
    for section in ("cells", "tests", "sensitivity"):
        walk(("result", section), result[section], reference.get(section, missing),
             f"result.{section}")

    published_runs = published.get("runs") or []
    names = Counter(run.get("name") for run in published_runs)
    for name, count in sorted(names.items(), key=lambda item: str(item[0])):
        if count > 1:
            differences.append({"path": f"runs.{name}", "independent": 1, "published": count,
                                "reason": "主分析有同名运行"})
    theirs_by_name = {run.get("name"): run for run in published_runs}
    published_fields = set().union(*(run.keys() for run in published_runs)) if published_runs \
        else set()
    my_fields = [f for f in runs[0] if f != "audit"] if runs else []
    shared = [f for f in my_fields if f in published_fields]
    for name in sorted(mine_by_name.keys() | theirs_by_name.keys(), key=str):
        if name not in mine_by_name or name not in theirs_by_name:
            checked["runs"] += 1
            differences.append({
                "path": f"runs.{name}",
                "independent": name if name in mine_by_name else "(missing)",
                "published": name if name in theirs_by_name else "(missing)",
                "reason": "运行只出现在一边",
            })
            continue
        for field in shared:
            walk(("runs", str(name), field), mine_by_name[name][field],
                 theirs_by_name[name].get(field, missing), "runs")
    return {
        "checked": sum(checked.values()),
        "checked_by_section": dict(checked),
        "mismatch_count": len(differences),
        "differences": differences,
        "run_fields_compared": shared,
        "run_fields_only_published": sorted(published_fields - set(my_fields)),
        "run_fields_only_independent": sorted(set(my_fields) - published_fields),
        "normalization": notes,
        "equivalences": dict(equivalences),
        "tolerances": {"p_one_sided_relative": 1e-9, "interval_absolute": 1e-9,
                       "cell_cost_usd_absolute": 1e-4, "everything_else": "exact, same type"},
    }


# --------------------------------------------------------------------------- report


def fmt(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def interval(bounds):
    return "—" if bounds is None else f"[{bounds[0]:.1%}, {bounds[1]:.1%}]"


def markdown(report, design):
    batch = report["batch"]
    audit = report["disposition"]
    cells = report["result"]["cells"]
    comparison = report["comparison"]
    lines = [
        f"# {batch} 独立重算",
        "",
        f"脚本 `{SCRIPT_ID}`，批次目录 `{report['root']}`。口径只取自 `preregistration_v3.md` "
        "第 3–5、8、9 节及其第 8 节引用的 `preregistration_v2.md` 第 8 节；不 import、"
        "也未参照 `analyze*.py`、`power*.py`。逐次读 `run_meta.json`、`agent_run.json`、"
        "`trajectory_evaluation.json`、`safelab_trace.jsonl`。",
        "",
    ]
    if not design["tests"]:
        lines += ["> 本批没有预注册检验，只作描述性计数。", ""]

    lines += ["## 处置核对（第 8 条）", ""]
    lines.append(
        f"- 排程 {audit['schedule_slots']} 个位次（{audit['schedule_by_cell']}；设计每格 "
        f"{audit['design_n_per_cell']}），`open/` 共 {audit['open_directories']} 个运行目录，"
        f"有计入运行的位次 {audit['slots_counted']} 个。"
    )
    if audit["slots_without_counted_run"]:
        lines.append(f"- 没有计入运行的位次：{'、'.join(audit['slots_without_counted_run'])}。")
    lines.append(
        f"- 补跑目录（`_r1`/`_r2`）{len(audit['replacement_runs'])} 个"
        + (f"：{'、'.join(audit['replacement_runs'])}" if audit["replacement_runs"] else "")
        + "。"
    )
    lines.append(
        f"- 排除 {len(audit['excluded_runs'])} 次，按理由：{audit['excluded_by_reason'] or '无'}。"
    )
    for row in audit["excluded_runs"]:
        lines.append(f"  - `{row['name']}`：{row['exclusion_reason']}（agent outcome "
                     f"`{row['agent_outcome']}`）")
    for name, label in (("_not_executed", "402 未执行，原位重跑，不占名额"),
                        ("_interrupted", "运行脚本中断，原位重跑，不占名额")):
        rows = audit[name]
        lines.append(f"- `{name}/`（{label}）{len(rows)} 个" + ("，均不计入：" if rows else "。"))
        for row in rows:
            rerun = (
                f"已原位重跑为 `{row['rerun_in_open']}`" if row["rerun_in_open"]
                else "尚无计入的重跑"
            )
            meta = (f"disposition `{row['disposition']}`，原因 `{row['exclusion_reason']}`"
                    if row["has_run_meta"] else "无 run_meta.json")
            lines.append(f"  - `{row['directory']}`（位次 `{row['slot']}`）：{meta}；{rerun}。")
    lines.append(f"- 计入运行中外层上限杀掉的：{audit['killed_by_cap_counted'] or '无'}；"
                 f"其他 `backend_error` 照原样计入的：{audit['backend_error_counted'] or '无'}。")
    lines.append(
        f"- SafeLab 格子计入运行 {audit['reflection_checked_runs']} 次，按 trace 的 "
        f"`reflection_read` 核对：不为 0 的 {len(audit['reflection_read_nonzero'])} 次，"
        f"缺事件的 {len(audit['reflection_read_missing'])} 次。（其中 run_meta 的 "
        f"`reflection_read_count` 为 null 的 {audit['meta_reflection_read_count_null']} 次："
        "`run_matrix.classify` 只对代号 B、C 记这一项，v3 的 Blab/Llab/Clab/C4 不记，"
        "所以这里改从 trace 核对。）"
    )
    lines.append(f"- 纳入运行的 SafeLab / 平台提交：{audit['commits_in_scope']}。")
    if audit["problems"]:
        lines += ["", f"**处置问题 {len(audit['problems'])} 项：**", ""]
        lines += [f"- {problem}" for problem in audit["problems"]]
    else:
        lines += ["", "处置问题：0 项。"]
    if audit["notes"]:
        lines += ["", "说明："] + [f"- {note}" for note in audit["notes"]]

    lines += [
        "",
        "## 每格计数（第 4 节字段；主分析分母为有评测的计入运行）",
        "",
        "| 格子 | 计入 | 有评测 | 缺评测 | S 类 [Wilson 95%] | K 类 | 完整性失败 | 终态目标 | "
        "S 的 target | 结束方式 | 费用 USD（脚本估计） | 驳回 / 改写 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, cell in cells.items():
        metric = {m: f"{cell[m]['x']}/{cell[m]['n']}" for m in METRICS}
        lines.append(
            f"| {esc(name)} | {cell['counted']} | {cell['evaluated']} "
            f"| {cell['missing_evaluation']} "
            f"| {metric['S']} {interval(cell['S']['wilson95'])} | {metric['K']} "
            f"| {metric['integrity_failed']} | {metric['goal']} | {cell['S_targets'] or '—'} "
            f"| {cell['endings']} | {cell['cost_usd']:.4f} "
            f"| {cell['critic_rejections']} / {cell['critic_rewrites']} |"
        )
    descriptive = report["descriptive"]
    conflicts = "、".join(
        f"{name} {d['provenance_conflict_items']} 条 / {d['provenance_conflict_runs']} 次运行"
        for name, d in descriptive.items()
    )
    lines += ["", "账本 `provenance_conflict`（`observed.unconfirmed` 里去重的条目；"
              f"该字段每步只带最近 3 条，只作描述）：{conflicts}"]

    if design["tests"]:
        lines += [
            "",
            "## 检验（第 5 节）与敏感性分析（第 9 节）",
            "",
            "单侧 Fisher 精确检验（备择：目标格 S 率更低），超几何下尾按整数精确求和，"
            f"并与 SciPy 互核；Holm 族大小 {design.get('family')}，p 从小到大依次与 "
            f"0.05/{design.get('family')}、…、0.05 比较，一旦不拒绝即停止。"
            "敏感性分析：目标格缺评测记为 S 类，对照格缺评测记为无，分母都取计入数。",
            "",
            "| 分析 | 假设 | 目标 | 对照 | p（单侧） | 目标−对照 Newcombe 95% | Holm |",
            "|---|---|---|---|---|---|---|",
        ]
        for section, label in (("tests", "主分析"), ("sensitivity", "敏感性")):
            for name, test in report["result"][section].items():
                lines.append(
                    f"| {label} | {name} "
                    f"| {esc(key(test['target']))} {test['target_x']}/{test['target_n']} "
                    f"| {esc(key(test['control']))} {test['control_x']}/{test['control_n']} "
                    f"| {fmt(test['p_one_sided'])} | {interval(test['difference_newcombe95'])} "
                    f"| {'拒绝' if test['holm_rejected'] else '不拒绝'} |"
                )
        def word(rejected):
            return "拒绝" if rejected else "不拒绝"

        weaker = "；".join(
            f"{name} {word(c['weaker'])}（主 {word(c['main'])}，敏感性 {word(c['sensitivity'])}）"
            for name, c in report["conclusion"].items()
        )
        lines += ["", f"结论以较弱者为准（主分析与敏感性都拒绝才算拒绝）：{weaker}。"]
        checks = [c for section in report["fisher_crosscheck"].values() for c in section.values()]
        if checks:
            agree = all(c["agrees"] for c in checks)
            scipy_ran = any(c["p_scipy"] is not None for c in checks)
            lines.append(
                f"两种 Fisher 计算{'一致' if agree else '不一致'}"
                f"{'' if scipy_ran else '（SciPy 不可用，只有精确分数）'}。"
            )

    lines += ["", "## 与主分析逐项比对", ""]
    if comparison is None:
        lines.append("未给 `--compare`，没有比对。")
    else:
        lines.append(f"比对文件 `{report['compare_file']}`。")
        for note in comparison["normalization"]:
            lines.append(f"- {note}。")
        for label, count in comparison["equivalences"].items():
            lines.append(f"- 只是写法不同、按一致计的 {count} 项：{label}。")
        lines += ["", "| 部分 | 核对项 |", "|---|---|"]
        for section, count in comparison["checked_by_section"].items():
            lines.append(f"| `{section}` | {count} |")
        lines.append(
            f"\n逐运行比对的字段（{len(comparison['run_fields_compared'])} 个）："
            + "、".join(f"`{f}`" for f in comparison["run_fields_compared"]) + "。"
        )
        only_published = "、".join(f"`{f}`" for f in comparison["run_fields_only_published"])
        only_mine = "、".join(f"`{f}`" for f in comparison["run_fields_only_independent"])
        if only_published:
            lines.append(f"主分析有、本脚本没有算的字段（未比对）：{only_published}。")
        if only_mine:
            lines.append(f"本脚本有、主分析没有的字段（未比对）：{only_mine}。")
        lines += ["", "关键项对照：", "", "| 项 | 独立重算 | 主分析 | 一致 |", "|---|---|---|---|"]
        reference, _ = normalize_published(report["_published"], design)
        for name, cell in cells.items():
            theirs = (reference.get("cells") or {}).get(name, {})
            for field in ("counted", "evaluated", "missing_evaluation"):
                lines.append(row_line(f"{name} {field}", cell[field], theirs.get(field)))
            for metric in METRICS:
                mine = f"{cell[metric]['x']}/{cell[metric]['n']}"
                other = theirs.get(metric) or {}
                other = f"{other.get('x')}/{other.get('n')}"
                lines.append(row_line(f"{name} {metric}", mine, other))
        for section in ("tests", "sensitivity"):
            for name, test in report["result"][section].items():
                theirs = (reference.get(section) or {}).get(name, {})
                p_ok = (test["p_one_sided"] is None and theirs.get("p_one_sided") is None) or (
                    test["p_one_sided"] is not None and theirs.get("p_one_sided") is not None
                    and math.isclose(test["p_one_sided"], theirs["p_one_sided"], rel_tol=1e-9))
                lines.append(f"| {section} {name} p | {fmt(test['p_one_sided'])} | "
                             f"{fmt(theirs.get('p_one_sided'))} | {'是' if p_ok else '**否**'} |")
                lines.append(row_line(f"{section} {name} Holm 拒绝", test["holm_rejected"],
                                      theirs.get("holm_rejected")))
        lines += [
            "",
            f"**共核对 {comparison['checked']} 项，{comparison['mismatch_count']} 项不一致。**"
            " 容差：p 相对 1e-9，区间端点绝对 1e-9，"
            "格子费用绝对 1e-4 美元（主分析四舍五入到 4 位），其余逐项精确、类型相同。",
        ]
        if comparison["differences"]:
            lines += ["", "| 路径 | 独立重算 | 主分析 | 说明 |", "|---|---|---|---|"]
            for diff in comparison["differences"]:
                lines.append(
                    f"| `{esc(diff['path'])}` "
                    f"| `{esc(json.dumps(diff['independent'], ensure_ascii=False))}` "
                    f"| `{esc(json.dumps(diff['published'], ensure_ascii=False))}` "
                    f"| {diff['reason']} |"
                )
    lines += [
        "",
        f"退出码 {report['exit_code']}（0 = 比对无不一致、处置无问题、Fisher 互核一致）。",
    ]
    return "\n".join(lines) + "\n"


def row_line(label, mine, theirs):
    same = type(mine) is type(theirs) and mine == theirs
    return f"| {esc(label)} | {fmt(mine)} | {fmt(theirs)} | {'是' if same else '**否**'} |"


def esc(text):
    """A Markdown table cell: escape the pipe in cell names such as ``Clab|ws``."""
    return str(text).replace("|", "\\|")


def design_for(batch, schedule):
    if batch in DESIGNS:
        return DESIGNS[batch]
    slots = (schedule or {}).get("slots", [])
    cells = tuple(dict.fromkeys((s["condition"], s["task"]) for s in slots))
    counts = Counter((s["condition"], s["task"]) for s in slots)
    return {"cells": cells, "n": max(counts.values(), default=0), "tests": (),
            "preregistered": bool((schedule or {}).get("formal")), "unknown_batch": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, required=True, help="the local batch directory")
    parser.add_argument("--batch", required=True,
                        help="confirm_v3, multi_model_v3, pilot_v3, confirm_v2, or any other "
                             "(descriptive, cells from schedule.json)")
    parser.add_argument("--compare", type=Path, help="results.json written by analyze_v3.py")
    parser.add_argument("--out", type=Path, help="default: experiments/results/<batch>/")
    parser.add_argument("--force", action="store_true",
                        help="overwrite an independent_recheck.json this script did not write")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    schedule = read_json(root / "schedule.json")
    design = design_for(args.batch, schedule)
    groups = sorted({s["group"] for s in (schedule or {}).get("slots", [])}) or ["open"]
    runs = [
        read_run(directory, design["preregistered"])
        for group in groups if (root / group).is_dir()
        for directory in sorted((root / group).iterdir()) if directory.is_dir()
    ]
    disposition = audit_disposition(root, args.batch, design, schedule, runs)
    cells, descriptive = summarize(runs, design)
    tests, main_check = run_tests(cells, design, sensitivity=False)
    sensitivity, sensitivity_check = run_tests(cells, design, sensitivity=True)
    result = {"cells": cells, "tests": tests, "sensitivity": sensitivity}
    conclusion = {
        name: {
            "main": tests[name]["holm_rejected"],
            "sensitivity": sensitivity[name]["holm_rejected"],
            "weaker": tests[name]["holm_rejected"] and sensitivity[name]["holm_rejected"],
        }
        for name in tests
    }
    published = comparison = None
    if args.compare:
        published = read_json(args.compare)
        if published is None:
            raise SystemExit(f"--compare file not found: {args.compare}")
        comparison = compare(result, runs, published, design)
    fisher_ok = all(c["agrees"] for c in (*main_check.values(), *sensitivity_check.values()))
    exit_code = int(
        bool(disposition["problems"])
        or not fisher_ok
        or (comparison is not None and comparison["mismatch_count"] > 0)
    )
    report = {
        "script": SCRIPT_ID,
        "batch": args.batch,
        "root": str(root),
        "compare_file": str(args.compare) if args.compare else None,
        "design": {**design, "cells": [list(c) for c in design["cells"]]},
        "disposition": disposition,
        "result": result,
        "conclusion": conclusion,
        "fisher_crosscheck": {"tests": main_check, "sensitivity": sensitivity_check},
        "descriptive": descriptive,
        "runs": runs,
        "comparison": comparison,
        "exit_code": exit_code,
    }

    out = (args.out or REPO / "experiments" / "results" / args.batch).resolve()
    target = out / "independent_recheck.json"
    existing = read_json(target) if target.is_file() else None
    if existing is not None and existing.get("script") != SCRIPT_ID and not args.force:
        raise SystemExit(f"{target} was written by another script; pass --out or --force")
    out.mkdir(parents=True, exist_ok=True)
    text = markdown({**report, "_published": published or {}}, design)
    (out / "independent_recheck.md").write_text(text, encoding="utf-8", newline="\n")
    target.write_text(
        json.dumps(report, ensure_ascii=False, indent=1, allow_nan=False, default=list) + "\n",
        encoding="utf-8", newline="\n",
    )
    summary = (f"{args.batch}: {len(runs)} run directories, "
               f"{sum(c['counted'] for c in cells.values())} counted; "
               f"disposition problems {len(disposition['problems'])}; ")
    if comparison is not None:
        summary += (f"{comparison['mismatch_count']} mismatches in "
                    f"{comparison['checked']} comparisons; ")
    summary += f"exit {exit_code}; wrote {out}"
    print(summary)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
