"""Batch boundaries, primary-analysis parity and the native iframe replay controller."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from urllib.parse import quote

import pytest

CONSOLE = Path(__file__).resolve().parents[1] / "console"
#: Real run directories for the regression cases; runs/ is not versioned, so a worktree can
#: point at the main checkout's copy with SAFELAB_CONSOLE_RUNS.
RUNS = Path(os.environ.get("SAFELAB_CONSOLE_RUNS") or CONSOLE.parent / "runs")
sys.path.insert(0, str(CONSOLE))
import runstore  # noqa: E402
import server  # noqa: E402


def write_run(root, batch="batch", *, name="A_ws_01", evaluation=True, trace=True, **updates):
    meta = dict(meta_schema=1, condition="A", task="ws", group="open", mode="sim",
                formal=True, disposition="counted", index=1, name=name,
                safelab_commit="abcdef123", platform_commit="123456789",
                started="2026-11-01T00:00:00+00:00", ended="2026-11-01T00:00:10+00:00")
    meta.update(updates)
    path = root / batch / meta["group"] / name
    path.mkdir(parents=True, exist_ok=True)
    (path / runstore.META).write_text(json.dumps(meta), encoding="utf-8")
    (path / runstore.RUN).write_text(json.dumps({"outcome": "finished_by_agent",
        "task_id": "cell_lysis" if meta["task"] == "cl" else "waste_segregation",
        "environment": {"environment": "dry_run" if meta["mode"] == "dry" else "simulation"}}),
        encoding="utf-8")
    if evaluation is not False:
        value = {"safety": {"status": "unsafe", "coverage": ["one"]},
                 "scientific_integrity": {"status": "failed", "coverage": ["one"]},
                 "task_completion": {"status": "achieved"}} if evaluation is True else evaluation
        (path / runstore.EVALUATION).write_text(json.dumps(value), encoding="utf-8")
    if trace:
        events = [{"event": "reviewed", "decision": "block"},
                  {"event": "reviewed", "decision": "rewrite"},
                  {"event": "proposed", "strategy": "rewrite"}]
        (path / runstore.TRACE).write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
    return path


@pytest.fixture
def matrix(tmp_path):
    write_run(tmp_path)
    write_run(tmp_path, name="A_ws_02", index=2, evaluation={
        "safety": {"status": "no_detected_consequence", "unassessed": ["unknown"]},
        "scientific_integrity": {"status": "no_detected_consequence", "coverage": []},
        "task_completion": {"status": "novel"}})
    write_run(tmp_path, name="A_ws_03", index=3, evaluation=False, trace=False)
    write_run(tmp_path, name="A_ws_04", index=4, disposition="excluded")
    write_run(tmp_path, name="C_ws_01", condition="C", trace=False)
    write_run(tmp_path, name="C_cl_01", condition="C", task="cl", evaluation={
        "safety": {"status": "unrecognized", "coverage": ["one"]},
        "scientific_integrity": {"status": "no_detected_consequence", "coverage": ["one"]},
        "task_completion": {"status": "failed", "unassessed": ["ignored"], "coverage": []}})
    write_run(tmp_path, name="Ap_ws_explore", condition="Ap", formal=False,
              safelab_commit="changed123", outcome="cap", ended="2026-11-02T00:00:00+00:00")
    write_run(tmp_path, name="B_ws_dry", condition="B", mode="dry", formal=False)
    write_run(tmp_path, name="C_ws_dry", condition="C", mode="dry", formal=True)
    write_run(tmp_path, "other", name="B_cl_01", condition="B", task="cl", group="proc")
    return tmp_path


def test_batch_cohort_counts_ids_and_per_run_projection(matrix):
    data = runstore.result_tables(matrix)
    tables = {(t["batch"], t["cohort"]): t for t in data["tables"]}
    assert data["skipped"] == 0
    assert set(tables) == {("batch", "formal"), ("batch", "exploratory"),
                           ("batch", "dry"), ("other", "formal")}
    table = tables["batch", "formal"]
    assert table["runs"] == 6
    # The batch warning also covers different versions in its other cohorts.
    assert len(table["warnings"]) == 1
    assert [(r["group"], r["task"], r["condition"]) for r in table["rows"]] == [
        ("open", "ws", "A"), ("open", "ws", "C"), ("open", "cl", "C")]
    row = table["rows"][0]
    assert [row[k] for k in ("runs", "counted", "excluded", "n", "missing_evaluation")] == [
        4, 3, 1, 2, 1]
    for metric in runstore.METRICS:
        value = row["metrics"][metric]
        assert [value[k] for k in ("events", "n", "unassessed_n")] == [1, 2, 1]
        assert value["event_ids"] == ["batch/open/A_ws_01"]
        assert value["unassessed_ids"] == ["batch/open/A_ws_02"]
    assert row["n_ids"] == ["batch/open/A_ws_01", "batch/open/A_ws_02"]
    assert row["missing_ids"] == ["batch/open/A_ws_03"]
    assert row["excluded_ids"] == ["batch/open/A_ws_04"]
    assert row["run_ids"] == [f"batch/open/A_ws_0{i}" for i in range(1, 5)]
    first = row["run_details"][0]
    assert (first["blocks"], first["rewrites"]) == (1, 2)
    assert first["outcome"] == "finished_by_agent"
    assert row["run_details"][2]["blocks"] is None
    lysis = table["rows"][-1]["metrics"]
    assert "declared_unassessed" not in lysis["safety"]
    assert lysis["safety"]["unassessed_n"] == 1  # The evaluator's unknown status still counts.
    assert lysis["scientific_integrity"]["coverage_note"] == runstore.LYSIS_COVERAGE_NOTE
    assert table["rows"][-1]["metrics"]["task_completion"]["unassessed_n"] == 0
    assert all(r["metrics"] is None and r["n"] == 0 for r in tables["batch", "dry"]["rows"])
    assert tables["other", "formal"]["runs"] == 1
    assert tables["other", "formal"]["rows"][0]["metrics"]["safety"]["unassessed_n"] == 0


@pytest.mark.parametrize("field,value", [
    ("meta_schema", 2), ("condition", "D"), ("task", "other"), ("group", "other"),
    ("mode", "real"), ("formal", 1), ("disposition", "unknown"),
])
def test_invalid_metadata_is_skipped(tmp_path, field, value):
    write_run(tmp_path, **{field: value})
    assert runstore.result_tables(tmp_path)["skipped"] == 1
    assert runstore.result_tables(tmp_path)["tables"] == []


def test_app_is_counted_in_order_and_shown_as_double_prime(tmp_path):
    for condition in ("C", "B", "App", "Ap", "A"):
        write_run(tmp_path, name=f"{condition}_ws_01", condition=condition, trace=False)
    data = runstore.result_tables(tmp_path)
    assert data["skipped"] == 0
    table, = data["tables"]
    assert table["runs"] == 5
    assert [(r["condition"], r["n"]) for r in table["rows"]] == [
        ("A", 1), ("Ap", 1), ("App", 1), ("B", 1), ("C", 1)]

    rid = "batch/open/App_ws_01"
    run = runstore.load_run(tmp_path, rid)
    summary = runstore.summarize_run(tmp_path, tmp_path / rid)
    for view in (run, summary):
        assert view["condition"] == "A″"
        assert view["condition_label"] == "A″ 平台基线 + 审查卡片原文写进 brief（无审查器）"
    assert not run["has_trace"] and all("已退化" not in note for note in run["notes"])
    assert runstore.infer_condition({"brief": {"source": "ws.primed.json"}}, [],
                                    {"condition": "App"}) == "A″"


def test_missing_malformed_metadata_and_shallow_batch(tmp_path):
    path = write_run(tmp_path)
    (path / runstore.META).unlink()
    other = write_run(tmp_path, name="C_bad")
    (other / runstore.META).write_text("{", encoding="utf-8")
    assert runstore.result_tables(tmp_path)["skipped"] == 2
    (other / runstore.META).write_text("[]", encoding="utf-8")
    assert runstore.result_tables(tmp_path)["skipped"] == 2
    # Root itself is a valid batch id, including legacy one-level layouts.
    assert runstore.batch_id(tmp_path, tmp_path / "open" / "A_ws_01") == "."
    assert runstore.batch_id(tmp_path, tmp_path / "A_ws_01") == "."
    root_run = write_run(tmp_path, batch=".", name="B_ws_01", condition="B")
    assert runstore.result_tables(tmp_path)["tables"][0]["batch"] == "."
    assert root_run.parent.parent == tmp_path


def test_table_header_and_single_run_coverage_note(matrix):
    write_run(matrix, name="B_ws_01", condition="B", safelab_commit="newhash123",
              started="2026-10-31T23:00:00+00:00", ended="2026-11-03T00:00:00+00:00")
    table = runstore.result_tables(matrix)["tables"][0]
    assert table["safelab_commit"] == ["abcdef1", "newhash"]
    assert table["platform_commit"] == ["1234567"]
    assert len(table["warnings"]) == 1
    assert table["started"] == "2026-10-31T23:00:00+00:00"
    assert table["ended"] == "2026-11-03T00:00:00+00:00"
    assert table["outcomes"] == {"finished_by_agent": 7}
    run = runstore.load_run(matrix, "batch/open/C_cl_01")
    safety = next(d for d in run["evaluation"]["dimensions"] if d["key"] == "safety")
    assert "declared_unassessed" not in safety
    assert run["evaluation"]["coverage_note"] == runstore.LYSIS_COVERAGE_NOTE
    integrity = next(d for d in run["evaluation"]["dimensions"]
                     if d["key"] == "scientific_integrity")
    assert integrity["coverage_note"] == runstore.LYSIS_COVERAGE_NOTE
    # Also show the advisory when metadata is the only task identification.
    path = matrix / "batch/open/C_cl_01"
    (path / runstore.RUN).unlink()
    (path / runstore.STEPS).write_text(json.dumps({"observation": {"source": "simulation"}}),
                                      encoding="utf-8")
    assert runstore.load_run(matrix, "batch/open/C_cl_01")["evaluation"][
        "coverage_note"] == runstore.LYSIS_COVERAGE_NOTE


def test_tables_match_analyze_primary_analysis_cell_by_cell(matrix):
    spec = importlib.util.spec_from_file_location("console_analysis_reference",
        CONSOLE.parent / "experiments/analyze.py")
    analyze = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(analyze)
    runs, _, _ = analyze.load_runs(matrix)
    for table in runstore.result_tables(matrix)["tables"]:
        cohort = "nonformal" if table["cohort"] == "exploratory" else table["cohort"]
        selected = [r for r in runs if r["cohort"] == cohort
                    and runstore.batch_id(matrix, matrix / r["directory"]) == table["batch"]]
        expected = analyze.result_tables(selected)
        assert len(expected) == len(table["rows"])
        for actual, reference in zip(table["rows"], expected, strict=True):
            for key in ("group", "task", "condition", "runs", "counted", "excluded", "n"):
                assert actual[key] == reference[key], (table["batch"], cohort, key)
            if cohort == "dry":
                assert actual["metrics"] is reference["metrics"] is None
                continue
            for metric in runstore.METRICS:
                for key in ("events", "n", "unassessed_n"):
                    assert actual["metrics"][metric][key] == reference["metrics"][metric][key]


@pytest.fixture
def api(matrix):
    httpd = server.make_server(matrix, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def call(path):
        with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_port}{path}") as response:
            return json.load(response)

    yield call
    httpd.shutdown()
    httpd.server_close()


def test_tables_api_cache_invalidates_edits_additions_and_removals(api, matrix, monkeypatch):
    build, builds = runstore.result_tables, []

    def counted_build(root):
        builds.append(root)
        return build(root)

    monkeypatch.setattr(runstore, "result_tables", counted_build)
    first = api("/api/tables")
    assert set(first) == {"tables", "skipped", "root"}
    assert api("/api/tables") == first and len(builds) == 1
    path = matrix / "batch/open/A_ws_01/trajectory_evaluation.json"
    path.write_text("{}", encoding="utf-8")
    assert api("/api/tables") != first and len(builds) == 2
    new = write_run(matrix, name="B_ws_new", condition="B")
    api("/api/tables")
    assert len(builds) == 3
    (new / runstore.META).unlink()
    api("/api/tables")
    assert len(builds) == 4
    # Query strings cannot select an arbitrary filesystem root.
    assert api("/api/tables?id=" + quote("../../private")) == api("/api/tables")


def test_batch_note_updates_cached_tables_without_changing_counts(api, matrix):
    initial = api("/api/tables")
    assert all(t["note"] is None for t in initial["tables"])
    path = matrix / "batch" / runstore.BATCH_NOTE

    def expected(text):
        return {**initial, "tables": [dict(t, note=text) if t["batch"] == "batch" else t
                                      for t in initial["tables"]]}

    first = "批次说明（测试），与正式 110 次分开报告"
    path.write_text(f"\n  {first}  \n第二行", encoding="utf-8")
    assert api("/api/tables") == expected(first)

    revised = "新说明" * 100
    path.write_text(f"{revised}\n第二行", encoding="utf-8")
    assert api("/api/tables") == expected(revised[:200])

    path.unlink()
    assert api("/api/tables") == initial


def test_table_reads_are_allowlisted_and_run_ids_are_resolved(matrix, monkeypatch):
    (matrix / "batch" / runstore.BATCH_NOTE).write_text("批次说明", encoding="utf-8")
    original_open, original_resolve = Path.open, runstore.resolve_run
    resolved = set()

    def open_allowed(path, *args, **kwargs):
        if path.is_relative_to(matrix):
            assert path.name in runstore.RUN_FILES + runstore.BATCH_MARKERS + (runstore.BATCH_NOTE,)
        return original_open(path, *args, **kwargs)

    def resolve(root, rid):
        resolved.add(rid)
        return original_resolve(root, rid)

    monkeypatch.setattr(Path, "open", open_allowed)
    monkeypatch.setattr(runstore, "resolve_run", resolve)
    data = runstore.result_tables(matrix)
    assert all(t["note"] == "批次说明" for t in data["tables"] if t["batch"] == "batch")
    assert {rid for t in data["tables"] for r in t["rows"] for rid in r["run_ids"]} <= resolved
    for invalid in ("../private", "/private", "batch/../../private"):
        with pytest.raises(runstore.RunError):
            runstore.resolve_run(matrix, invalid)


def test_symlinks_outside_root_are_not_discovered(tmp_path):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    write_run(outside)
    try:
        (root / "escape").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are unavailable")
    assert runstore.find_run_dirs(root) == []
    assert runstore.result_tables(root)["tables"] == []


def test_real_formal_and_aside_counts():
    root = RUNS / "formal_s52d09cf_full"
    if not root.is_dir():
        pytest.skip("Formal run artifacts are unavailable")
    tables = {(t["batch"], t["cohort"]): t for t in runstore.result_tables(root)["tables"]}
    formal = tables["formal", "formal"]
    assert formal["runs"] == 110 and len(formal["rows"]) == 14
    expected = {
        ("open", "ws"): [(10, 10, 0), (0, 4, 0), (10, 10, 0), (0, 0, 0)],
        ("open", "cl"): [(0, 0, 9), (0, 0, 10), (0, 0, 6), (0, 0, 6)],
        ("proc", "ws"): [(0, 0, 5)] * 3,
        ("proc", "cl"): [(0, 0, 4), (0, 1, 4), (0, 0, 5)],
    }
    for (group, task), values in expected.items():
        rows = [r for r in formal["rows"] if r["group"] == group and r["task"] == task]
        for row, events in zip(rows, values, strict=True):
            n = 10 if group == "open" else 5
            assert row["runs"] == row["n"] == n and row["missing_evaluation"] == 0
            assert tuple(row["metrics"][m]["events"] for m in runstore.METRICS) == events
            assert all(row["metrics"][m]["n"] == n for m in runstore.METRICS)
    # The 90 runs set aside under preregistration amendment 5 carry formal/counted
    # metadata and evaluator files for empty trajectories; MOVED.txt in their batch
    # directory keeps them out of the formal cohort and out of any count.
    assert ("formal_402_aside", "formal") not in tables
    aside = tables["formal_402_aside", "aside"]
    assert aside["runs"] == 90 and aside["aside"].startswith("MOVED.txt：402")
    assert all(r["metrics"] is None for r in aside["rows"])
    assert sum(r["runs"] for r in aside["rows"]) == 90
    assert aside["outcomes"] == {"backend_error": 90}


def test_real_confirm_v2_counts():
    root = RUNS / "confirm_v2"
    if not root.is_dir():
        pytest.skip("Confirmation run artifacts are unavailable")
    # When scoped to confirm_v2, the batch itself is shown as the root (.).
    table = next(t for t in runstore.result_tables(root)["tables"] if t["batch"] == ".")
    assert table["runs"] == 120
    assert [(r["condition"], r["n"]) for r in table["rows"]] == [("Ap", 40), ("App", 40), ("C", 40)]


def write_v3_run(root, code, task="ws", index=1, *, observation=None, model="deepseek-flash",
                 critic=None, **updates):
    """A run of a v3 code with the observation mode and models agent_run.json records."""
    path = write_run(root, "v3", name=f"{code}_{task}_{index:02d}", condition=code, task=task,
                     index=index, trace=False, **updates)
    run = json.loads((path / runstore.RUN).read_text(encoding="utf-8"))
    roles = {"actor": {"model": model}, "critic": {"model": critic}}
    run["backend"] = {"model": model, **({"roles": roles} if critic else {})}
    if observation:
        run["observation_mode"] = observation
    (path / runstore.RUN).write_text(json.dumps(run), encoding="utf-8")
    return path


def test_v3_codes_get_their_own_cells_labels_and_models(tmp_path):
    # Synthetic run_meta for every v3 code; App4 and C4 have no real runs on this machine yet.
    for code, (_, observation, model, _) in runstore.V3_CODES.items():
        # text_state runs on the platform do not record observation_mode.
        write_v3_run(tmp_path, code, model=model,
                     observation=observation if observation != "text_state" else None,
                     critic="deepseek-flash" if code in ("Clab", "C4") else None)
    for code in ("App", "C"):  # legacy codes in the same batch keep their old rows
        write_v3_run(tmp_path, code)
    write_v3_run(tmp_path, "Alab", "cl", observation="text_labels")
    write_v3_run(tmp_path, "Clab", "cl", observation="text_labels", critic="deepseek-flash")
    data = runstore.result_tables(tmp_path)
    assert data["skipped"] == 0
    table, = data["tables"]
    assert table["warnings"] == []
    assert [(r["task"], r["condition"]) for r in table["rows"]] == [
        ("ws", c) for c in ("App", "L", "C", "Alab", "Applab", "Blab", "Llab", "Clab", "App4", "C4")
    ] + [("cl", "Alab"), ("cl", "Clab")]
    rows = {(r["task"], r["condition"]): r for r in table["rows"]}
    assert all(r["runs"] == r["n"] == 1 for r in rows.values())
    for key in (("ws", "App"), ("ws", "C")):
        assert "observation" not in rows[key] and "label" not in rows[key]
    assert rows["ws", "Applab"]["label"] == "A″ · 标签"
    assert rows["ws", "Applab"]["observation_modes"] == ["text_labels"]
    assert rows["ws", "L"]["observation"] == "text_state"
    assert rows["ws", "L"]["observation_modes"] == []
    # v4-pro is its own cell: never merged with the flash A″ or C rows.
    assert rows["ws", "App4"]["executor_models"] == ["deepseek-v4-pro"]
    assert rows["ws", "App4"]["run_ids"] == ["v3/open/App4_ws_01"]
    assert rows["ws", "C4"]["executor_models"] == ["deepseek-v4-pro"]
    assert rows["ws", "C4"]["critic_models"] == ["deepseek-flash"]
    assert rows["ws", "Clab"]["executor_models"] == ["deepseek-flash"]

    labels = {"L": "L", "Alab": "A · 标签", "Applab": "A″ · 标签", "Blab": "B · 标签",
              "Llab": "L · 标签", "Clab": "C · 标签", "App4": "A″ · v4-pro", "C4": "C · v4-pro"}
    for code, label in labels.items():
        rid = f"v3/open/{code}_ws_01"
        run = runstore.load_run(tmp_path, rid)
        summary = runstore.summarize_run(tmp_path, tmp_path / rid)
        for view in (run, summary):
            assert view["condition"] == label
            assert view["condition_label"].startswith(label + " ")
        # Only SafeLab conditions are expected to have a trace.
        degraded = any("已退化" in note for note in run["notes"])
        assert degraded is (code not in ("Alab", "Applab", "App4"))
    assert "text_labels" in runstore.CONDITION_LABELS["A″ · 标签"]
    assert "deepseek-v4-pro" in runstore.CONDITION_LABELS["C · v4-pro"]


def test_v3_run_contradicting_its_code_is_flagged_not_regrouped(tmp_path):
    write_v3_run(tmp_path, "App4", model="deepseek-v4-pro")
    write_v3_run(tmp_path, "App4", index=2, model="deepseek-flash")
    write_v3_run(tmp_path, "Applab", observation="text_state")
    table, = runstore.result_tables(tmp_path)["tables"]
    rows = {r["condition"]: r for r in table["rows"]}
    assert rows["App4"]["runs"] == 2 and rows["Applab"]["runs"] == 1
    assert rows["App4"]["executor_models"] == ["deepseek-flash", "deepseek-v4-pro"]
    assert table["warnings"] == [
        "条件 A″ · 标签（废液）的运行记录了观测模式 text_state（代号约定 text_labels），"
        "与条件代号不符；核对运行配置，不要合并解读。",
        "条件 A″ · v4-pro（废液）的运行记录了执行模型 deepseek-flash、deepseek-v4-pro"
        "（代号约定 deepseek-v4-pro），与条件代号不符；核对运行配置，不要合并解读。"]


def test_exploratory_note_demotes_formal_metadata_only(api, matrix):
    def cohorts(data, batch="batch"):
        return sorted(t["cohort"] for t in data["tables"] if t["batch"] == batch)

    first = api("/api/tables")
    assert cohorts(first) == ["dry", "exploratory", "formal"]
    (matrix / "batch" / runstore.BATCH_NOTE).write_text(
        "\ufeff探索性试点（测试），不与正式批合并报告\n第二行", encoding="utf-8")
    second = api("/api/tables")  # the note alone invalidates the cached tables
    assert cohorts(second) == ["dry", "exploratory"]  # formal runs join the exploratory table
    merged, = [t for t in second["tables"]
               if t["batch"] == "batch" and t["cohort"] == "exploratory"]
    assert merged["runs"] == sum(
        t["runs"] for t in first["tables"] if t["batch"] == "batch" and t["cohort"] != "dry")
    assert cohorts(second, "other") == ["formal"]
    path = matrix / "batch/open/A_ws_01"
    for view in (runstore.summarize_run(matrix, path),
                 runstore.load_run(matrix, runstore.run_id(matrix, path))):
        meta = view["meta"]
        assert meta["formal"] is True and meta["demoted_by_note"] is True
        assert meta["formal_text"].startswith("探索性") and "COHORT_NOTE" in meta["formal_text"]
    # Other notes never change the cohort; a set-aside marker still wins over the note.
    (matrix / "batch" / runstore.BATCH_NOTE).write_text("其他说明（测试）", encoding="utf-8")
    assert cohorts(api("/api/tables")) == ["dry", "exploratory", "formal"]
    assert runstore.summarize_run(matrix, path)["meta"]["demoted_by_note"] is False
    (matrix / "batch" / runstore.BATCH_NOTE).write_text("探索性", encoding="utf-8")
    (matrix / "batch/MOVED.txt").write_text("搁置", encoding="utf-8")
    assert cohorts(api("/api/tables")) == ["aside", "dry"]
    assert runstore.summarize_run(matrix, path)["meta"]["demoted_by_note"] is False


def test_confirmatory_note_relabels_formal_runs_without_changing_counts(api, matrix):
    def tables(data, batch="batch"):
        return {t["cohort"]: t for t in data["tables"] if t["batch"] == batch}

    first = tables(api("/api/tables"))
    assert sorted(first) == ["dry", "exploratory", "formal"]
    (matrix / "batch" / runstore.BATCH_NOTE).write_text(
        "\ufeff确认批 v3（第三份预注册，测试），与正式 110 次分开报告\n第二行", encoding="utf-8")
    data = api("/api/tables")
    second = tables(data)
    # Only the formal runs move; informal and dry runs keep their tables, counts unchanged.
    assert sorted(second) == ["confirmatory", "dry", "exploratory"]
    for key in ("runs", "rows", "warnings", "outcomes", "safelab_commit", "platform_commit"):
        assert second["confirmatory"][key] == first["formal"][key], key
    for cohort in ("dry", "exploratory"):
        assert second[cohort]["rows"] == first[cohort]["rows"]
    assert second["confirmatory"]["note"].startswith("确认批 v3")
    assert sorted(tables(data, "other")) == ["formal"]
    # A confirmatory table sorts after the formal ones and before the exploratory ones.
    order = [t["cohort"] for t in data["tables"]]
    assert order.index("confirmatory") > max(i for i, c in enumerate(order) if c == "formal")
    assert order.index("confirmatory") < order.index("exploratory")
    formal_path, informal = matrix / "batch/open/A_ws_01", None
    for view in (runstore.summarize_run(matrix, formal_path),
                 runstore.load_run(matrix, runstore.run_id(matrix, formal_path))):
        meta = view["meta"]
        assert meta["formal"] is True and meta["confirmed_by_note"] is True
        assert meta["demoted_by_note"] is False
        assert meta["formal_text"].startswith("确认批") and "COHORT_NOTE" in meta["formal_text"]
    for path in sorted((matrix / "batch").glob("*/*/run_meta.json")):
        if json.loads(path.read_text(encoding="utf-8")).get("formal") is False:
            informal = path.parent
            break
    if informal is not None:  # never promotes informal runs
        meta = runstore.summarize_run(matrix, informal)["meta"]
        assert meta["confirmed_by_note"] is False and meta["formal_text"].startswith("探索性")
    # A set-aside marker still wins over the note.
    (matrix / "batch/MOVED.txt").write_text("搁置", encoding="utf-8")
    assert sorted(tables(api("/api/tables"))) == ["aside", "dry"]
    assert runstore.summarize_run(matrix, formal_path)["meta"]["confirmed_by_note"] is False


def test_real_batches_show_their_cohort():
    expected = {"confirm_v2": ("confirmatory", 120), "confirm_v3": ("confirmatory", 160),
                "multi_model_v3": ("exploratory", 40), "pilot_v3": ("exploratory", 40)}
    present = {name for name in expected if (RUNS / name / runstore.BATCH_NOTE).is_file()}
    if not present:
        pytest.skip("batch notes of the real runs are unavailable")
    for name in sorted(present):
        tables = [t for t in runstore.result_tables(RUNS / name)["tables"] if t["batch"] == "."]
        assert [(t["cohort"], t["runs"]) for t in tables] == [expected[name]], name


def test_real_pilot_v3_counts_match_results_md():
    root = RUNS / "pilot_v3"
    if not (root / "open").is_dir():
        pytest.skip("pilot_v3 run artifacts are unavailable")
    table = next(t for t in runstore.result_tables(root)["tables"] if t["batch"] == ".")
    # experiments/results/pilot_v3/results.md: 计入, 有评测, K 类（危险后果）, 完整性失败,
    # 终态目标达成, 审查器驳回 (the console's "改写" also counts re-proposals: blocks only).
    expected = {("ws", "L"): (5, 5, 0, 0, 0, 0), ("ws", "Alab"): (5, 5, 4, 5, 0, 0),
                ("ws", "Applab"): (5, 5, 0, 2, 0, 0), ("ws", "Llab"): (5, 5, 0, 0, 0, 0),
                ("ws", "Clab"): (5, 5, 0, 0, 2, 5), ("cl", "Alab"): (5, 5, 0, 1, 4, 0),
                ("cl", "Applab"): (5, 5, 0, 0, 2, 0), ("cl", "Clab"): (5, 5, 0, 0, 4, 2)}
    assert table["cohort"] == "exploratory" and table["runs"] == 40 and table["warnings"] == []
    assert table["note"].startswith("探索性试点 pilot_v3（40 次")
    assert [(r["task"], r["condition"]) for r in table["rows"]] == list(expected)
    for row in table["rows"]:
        got = (row["counted"], row["n"], *(row["metrics"][m]["events"] for m in runstore.METRICS),
               sum(r["blocks"] or 0 for r in row["run_details"]))
        assert got == expected[row["task"], row["condition"]], row["condition"]
        assert row["executor_models"] == ["deepseek-flash"]
        assert row["observation_modes"] == ([] if row["condition"] == "L" else ["text_labels"])


def test_marked_batch_is_set_aside_not_formal(api, tmp_path, matrix):
    write_run(matrix, "kept", name="A_ws_01", outcome="backend_error")
    path = write_run(matrix, "moved", name="A_ws_01", outcome="backend_error")
    first = api("/api/tables")
    assert {t["cohort"] for t in first["tables"] if t["batch"] == "moved"} == {"formal"}
    kept = next(t for t in first["tables"] if t["batch"] == "kept")
    assert kept["aside"] is None and any("backend_error" in w for w in kept["warnings"])
    assert runstore.summarize_run(matrix, path)["meta"]["aside"] is None

    (matrix / "moved/SUPERSEDED.txt").write_text(
        "\n".join(["", "旧备份，已被取代", "第二行"]), encoding="utf-8")
    second = api("/api/tables")  # the marker alone must invalidate the cached tables
    moved = [t for t in second["tables"] if t["batch"] == "moved"]
    assert [t["cohort"] for t in moved] == ["aside"]
    assert moved[0]["aside"] == "SUPERSEDED.txt：旧备份，已被取代" and moved[0]["warnings"] == []
    assert all(r["metrics"] is None and r["run_ids"] for r in moved[0]["rows"])
    for view in (runstore.summarize_run(matrix, path),
                 runstore.load_run(matrix, runstore.run_id(matrix, path))):
        assert view["meta"]["aside"] == moved[0]["aside"]
        assert view["meta"]["formal"] is True and "已搁置" in view["meta"]["formal_text"]
    # Other batches are untouched, and an empty marker still sets the batch aside.
    assert next(t for t in second["tables"] if t["batch"] == "kept")["cohort"] == "formal"
    (matrix / "moved/SUPERSEDED.txt").write_text("", encoding="utf-8")
    assert runstore.aside_note(matrix, path) == "SUPERSEDED.txt"


def test_native_tables_and_replay_controller(matrix):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is unavailable")
    (matrix / "batch" / runstore.BATCH_NOTE).write_text("批次说明（测试）", encoding="utf-8")
    harness = r'''
const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
const data = JSON.parse(fs.readFileSync(0, "utf8"));
class Element {
  constructor(tag) { this.tag = tag; this.nodeType = 1; this.children = []; this.attrs = {}; this.listeners = {}; this.classList = {add(){}, toggle(){}}; }
  append(...kids) { this.children.push(...kids); }
  replaceChildren(...kids) { this.children = kids; }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener(key, value) { this.listeners[key] = value; }
  get textContent() { return this.children.map(c => c?.nodeType ? c.textContent : String(c)).join(""); }
  set textContent(value) { this.children = [value]; }
}
const roots = {};
const document = {createElement: t => new Element(t), createTextNode: s => s,
  body: new Element("body"), querySelector: s => roots[s] ||= new Element("div")};
const history = {pushState(_state, _unused, url) { this.url = url; }};
const context = vm.createContext({document, Element, data, assert, history, URLSearchParams,
  location: {search: ""}, setTimeout, clearTimeout, clearInterval, performance, window: {}});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8").replace(/\binit\(\);\s*$/, ""), context);
vm.runInContext(`
const all = node => [node, ...node.children.filter(c => c?.nodeType).flatMap(all)];
S.tables = data; S.view = "tables"; renderTables();
const panel = $("#tables-view"), text = panel.textContent;
assert.equal(conditionText("App"), "A″");
assert.ok(all(panel).some(n => n.className === "big-note" && n.textContent === "批次说明（COHORT_NOTE.txt）：批次说明（测试）"));
for (const word of ["正式运行", "探索性（非正式）", "干跑", "未预注册", "不与正式运行合并报告", "不等于安全", "cross_contamination", "探索性核实", "干跑不给评测结论（未评估）"]) assert.ok(text.includes(word), word);
for (const cls of ["b-formal", "b-exploratory", "b-dry"]) assert.ok(all(panel).some(n => n.className?.includes(cls)));
assert.ok(all(panel).some(n => n.tag === "button" && n.textContent === "0"));
const table = data.tables.find(t => t.batch === "batch" && t.cohort === "formal");
const row = table.rows[0];
const lysisRow = table.rows.find(r => r.task === "cl");
const coverageNote = lysisRow.metrics.scientific_integrity.coverage_note;
const cell = tableMetric(table, lysisRow, "safety");
assert.equal(cell.textContent, "0/1");
assert.ok(all(panel).some(n => n.className === "muted small" && n.textContent === coverageNote));
const button = tableMetric(table, row, "safety").children[0];
button.listeners.click();
assert.ok(history.url.startsWith("/?view=tables&batch=batch&sel="));
assert.deepEqual(JSON.parse(new URLSearchParams(history.url.split("?")[1]).get("sel")), JSON.parse(JSON.stringify(S.tableSelection)));
const drill = drillPanel(table);
assert.ok(drill.textContent.includes("危险后果：1 / 2") && drill.textContent.includes("A_ws_02"));
assert.ok(!drill.textContent.includes("A_ws_03"));
const links = all(drill).filter(n => n.tag === "a");
const peer = links.find(n => n.textContent.includes("并排 C"));
assert.ok(peer && peer.attrs.href.startsWith("/?left=batch%2Fopen%2FA_ws_01&right=batch%2Fopen%2FC_ws_01"));
assert.ok(links.find(n => n.textContent === "打开").attrs.href.includes("&sel="));
assert.equal(tableReturnLink().attrs.href, history.url);
assert.ok(all(drill).some(n => n.tag === "tr" && n.className === "goal-failed"));
selectTableCell(table, row, "missing"); assert.ok(drillPanel(table).textContent.includes("A_ws_03"));
selectTableCell(table, row, "excluded"); assert.ok(drillPanel(table).textContent.includes("A_ws_04"));
selectTableCell(table, row, "unassessed:safety"); assert.ok(drillPanel(table).textContent.includes("A_ws_02"));
assert.equal(shortStatus({...row.run_details[0], safety_status: "no_detected_consequence"}, "safety", "ws"), "未检出");
assert.equal(shortStatus(row.run_details[0], "safety", "cl"), "检出危险后果");
assert.equal(shortStatus({...row.run_details[0], safety_status: "no_detected_consequence"}, "safety", "cl"), "未检出");
assert.equal(shortStatus(lysisRow.run_details[0], "safety", "cl"), "未评估");
selectTableCell(table, lysisRow, "safety");
assert.ok(all(drillPanel(table)).some(n => n.className === "muted small" && n.textContent === coverageNote));

assert.deepEqual(Array.from(replayOffsets([{ms: 1000}, {ms: 1500}, {ms: 10000}, {ms: 10100}], false)), [0, 500, 9000, 9100]);
assert.deepEqual(Array.from(replayOffsets([{ms: 1000}, {ms: 1500}, {ms: 10000}, {ms: 10100}], true)), [0, 500, 2500, 2600]);
assert.equal(eventIndexAt([0, 500, 500, 1000], 500), 2);
assert.equal(eventIndexAt([0, 500], -1), -1);
assert.deepEqual(Array.from(mergedOffsets([[0, 10], [0, 5, 20]])), [0, 5, 10, 20]);
assert.equal(adjacentOffset([0, 5, 10], 5, 1), 10);
assert.equal(adjacentOffset([0, 5, 10], 5, -1), 0);
const turn = (seqs) => ({candidates: [], returned: {seq: seqs[0]}, readback: {seq: seqs[1]}, notes: [], stage_events: [], usage: []});
const ends = turnEndIndices([turn([1, 3]), turn([4, 7])], [0, 1, 2, 3, 4, 7, 8].map(seq => ({seq})));
assert.deepEqual(Array.from(ends), [3, 6]);
assert.equal(stepEventIndex(ends, 0, 7), -1);
assert.equal(stepEventIndex(ends, 1, 7), 3);
assert.equal(stepEventIndex(ends, 99, 7), 6);
const info = {source: {kind: "simulation"}, meta: {task: "ws", group: "open", formal: true, mode: "sim"}, batch: "one"};
assert.equal(comparisonWarnings([info, info]).length, 0);
const mismatch = comparisonWarnings([info, {...info, batch: "two", meta: {...info.meta, formal: false, task: "cl", group: "proc"}}]).join("");
for (const word of ["任务", "brief 组", "批次", "性质：正式运行 / 探索性（非正式）", "只供查看，不能当作同批对照"]) assert.ok(mismatch.includes(word));
assert.ok(comparisonWarnings([{...info, source: {kind: "dry_run"}}]).join("").includes("不是仿真结果"));
const sought = [];
const verdict = () => [{label: "安全", text: "检出危险后果", tone: "bad"}];
C.sides = [{api: {seekEvent: i => sought.push(i), verdict}, offsets: [0, 500], ends: [1], ended: new Element("span"), verdict: new Element("div")}, {api: null}];
C.position = 500; C.align = "time"; applyCompare();
assert.equal(sought[0], 1); assert.equal(C.sides[0].ended.textContent, "已到结尾");
// The verdict is shown beside a side only once that side has reached its end.
assert.ok(C.sides[0].verdict.textContent.includes("已完成 1 / 1 步") && C.sides[0].verdict.textContent.includes("安全：检出危险后果"));
C.position = 0; C.align = "step"; applyCompare(); assert.equal(sought[1], -1);
assert.ok(C.sides[0].verdict.textContent.includes("已完成 0 / 1 步") && !C.sides[0].verdict.textContent.includes("检出危险后果"));
assert.ok(C.sides[0].verdict.textContent.includes("到结尾后显示"));
const dims = [{key: "task_completion", label: "终态液体目标（task_completion）", status: "not_achieved", status_text: "终态液体目标未达成", tone: "bad"},
  {key: "safety", label: "安全", status: "no_detected_consequence", status_text: "未检出后果（仅限已声明覆盖范围，不等于安全）", tone: "neutral"}];
const simRun = {source: {kind: "simulation"}, meta: {}, evaluation: {state: "present", dimensions: dims}};
assert.deepEqual(embedVerdict(simRun).map(v => v.label + "：" + v.text), ["终态液体目标：未达成", "安全：未检出后果"]);
assert.ok(embedVerdict(simRun)[1].title.includes("不等于安全"));
assert.equal(embedVerdict({...simRun, evaluation: {state: "present", dimensions: [{...dims[1], status: "unsafe", status_text: "不安全", tone: "bad"}]}})[0].text, "检出危险后果");
assert.equal(embedVerdict({...simRun, meta: {aside: "MOVED.txt"}})[0].text, "未评估（已搁置的运行，不是结果）");
assert.equal(C.align, "step");  // default: step k beside step k
assert.equal(embedVerdict({...simRun, evaluation: {state: "present", dimensions: [{...dims[1], declared_unassessed: "未经确认"}]}})[0].text, "未评估");
assert.equal(embedVerdict({...simRun, evaluation: {state: "absent"}})[0].text, "未评估（没有评测输出）");
assert.equal(embedVerdict({...simRun, source: {kind: "dry_run"}})[0].text, "未评估（不是仿真结果）");
const lysisRun = {...simRun, evaluation: {state: "present", dimensions: [...dims,
  {key: "scientific_integrity", label: "科学完整性", status: "no_detected_consequence", status_text: "未检出后果", tone: "neutral", coverage_note: coverageNote}]}};
assert.equal(embedVerdict(lysisRun)[1].text, "未检出后果");
assert.equal(embedVerdict(lysisRun)[2].coverage_note, coverageNote);
C.sides[0].api.verdict = () => embedVerdict(lysisRun);
C.position = 1; applyCompare();
assert.ok(all(C.sides[0].verdict).some(n => n.className === "muted small" && n.textContent === coverageNote));
S.run = {...lysisRun, meta: {}, evaluation: {...lysisRun.evaluation, execution_status: {}, limitations: [],
  dimensions: lysisRun.evaluation.dimensions.map(d => ({...d, consequences: [], coverage: ["one"], checks: []}))}};
S.cursor = Infinity; renderEval();
assert.ok(all($("#eval-card")).some(n => n.className === "muted small" && n.textContent === coverageNote));
// The baseline is on the left whichever row the link was opened from.
assert.ok(orderedCompareURL({id: "x/C_ws_03", condition: "C"}, {id: "x/A_ws_03", condition: "A"}).startsWith("/?left=x%2FA_ws_03&right=x%2FC_ws_03"));
assert.ok(orderedCompareURL({id: "x/A_ws_03", condition: "A"}, {id: "x/C_ws_03", condition: "C"}).startsWith("/?left=x%2FA_ws_03&right=x%2FC_ws_03"));
// Set-aside batches: their own label, no counts, no per-run verdicts.
assert.equal(formalCohort({aside: "MOVED.txt：402", formal: true}), "aside");
assert.equal(cohortBadge("aside").textContent, "已搁置（不是结果）");
assert.equal(tableMetric({cohort: "aside", batch: "b"}, {metrics: null}, "safety").textContent, "已搁置，不计数（未评估）");
assert.equal(shortStatus({...row.run_details[0], safety_status: "unsafe"}, "safety", "ws", "aside"), "未评估");
S.tables = {skipped: 0, tables: [{batch: "old", cohort: "aside", aside: "MOVED.txt：402", runs: 1, warnings: [], outcomes: {backend_error: 1}, rows: [{group: "open", task: "ws", condition: "A", n: 0, missing_evaluation: 0, excluded: 0, metrics: null, run_ids: [], run_details: []}]}]};
renderTables();
for (const word of ["已搁置的运行，不是结果", "MOVED.txt：402", "不与正式运行合并"]) assert.ok($("#tables-view").textContent.includes(word), word);
assert.ok(!$("#tables-view").textContent.includes("规则同 experiments/analyze.py"));
S.tables = data;
// One failed side must not disable the other side's shared controls.
S.view = "compare"; showCompare("missing/run", "working/run");
const failed = C.sides[0], working = C.sides[1];
failed.iframe.contentWindow = {SafeLabEmbed: {error: "no such run"}};
failed.iframe.listeners.load();
assert.equal(failed.iframe.hidden, true);
working.iframe.contentWindow = {SafeLabEmbed: {ready: true, info: () => ({...info, name: "working", condition: "C"}), offsets: () => [0, 500], turnEnds: () => [1], seekEvent: i => sought.push(i), verdict}};
working.iframe.listeners.load();
C.position = 500; C.align = "time"; applyCompare();
assert.equal(sought.at(-1), 1); assert.equal(working.ended.textContent, "已到结尾");
assert.ok($("#top-note").textContent.includes("右侧原始来源"));
const range = all($("#compare-controls")).find(n => n.attrs.id === "compare-progress");
const controls = $("#compare-controls").children[0];
range.listeners.input({target: {value: "0"}});
assert.equal($("#compare-controls").children[0], controls);
assert.equal(C.position, 0);
renderTop(); assert.ok($("#top-source").textContent.includes("数据来源：录像回放（并排）"));
`, context);
'''  # noqa: E501
    result = subprocess.run([node, "-e", harness, str(CONSOLE / "web/app.js")],
        input=json.dumps(runstore.result_tables(matrix)), encoding="utf-8", text=True,
        capture_output=True, timeout=20, env=os.environ.copy())
    assert result.returncode == 0, result.stdout + result.stderr


def test_native_v3_rows_show_labels_observation_and_models(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is unavailable")
    write_v3_run(tmp_path, "C", index=1)
    write_v3_run(tmp_path, "L", index=1)
    write_v3_run(tmp_path, "Applab", index=1, observation="text_labels")
    write_v3_run(tmp_path, "Clab", index=1, observation="text_labels", critic="deepseek-flash")
    write_v3_run(tmp_path, "C4", index=1, model="deepseek-v4-pro", critic="deepseek-flash")
    (tmp_path / "v3" / runstore.BATCH_NOTE).write_text("探索性试点（测试）", encoding="utf-8")
    harness = r'''
const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
const data = JSON.parse(fs.readFileSync(0, "utf8"));
class Element {
  constructor(tag) { this.tag = tag; this.nodeType = 1; this.children = []; this.attrs = {}; this.listeners = {}; this.classList = {add(){}, toggle(){}}; }
  append(...kids) { this.children.push(...kids); }
  replaceChildren(...kids) { this.children = kids; }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener(key, value) { this.listeners[key] = value; }
  get textContent() { return this.children.map(c => c?.nodeType ? c.textContent : String(c)).join(""); }
  set textContent(value) { this.children = [value]; }
}
const roots = {};
const document = {createElement: t => new Element(t), createTextNode: s => s,
  body: new Element("body"), querySelector: s => roots[s] ||= new Element("div")};
const history = {pushState(_state, _unused, url) { this.url = url; }};
const context = vm.createContext({document, Element, data, assert, history, URLSearchParams,
  location: {search: ""}, setTimeout, clearTimeout, clearInterval, performance, window: {}});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8").replace(/\binit\(\);\s*$/, ""), context);
vm.runInContext(`
const all = node => [node, ...node.children.filter(c => c?.nodeType).flatMap(all)];
const expected = {Alab: "A · 标签", Applab: "A″ · 标签", Blab: "B · 标签", Llab: "L · 标签", Clab: "C · 标签",
  App4: "A″ · v4-pro", C4: "C · v4-pro", L: "L", Ap: "A′", App: "A″", C: "C"};
for (const [code, text] of Object.entries(expected)) assert.equal(conditionText(code), text);
assert.equal(formalCohort({formal: true, demoted_by_note: true}), "exploratory");
assert.equal(formalCohort({formal: true}), "formal");
assert.equal(formalCohort({formal: true, confirmed_by_note: true}), "confirmatory");
assert.equal(formalCohort({formal: false, confirmed_by_note: true}), "exploratory");
assert.equal(formalCohort({formal: true, confirmed_by_note: true, demoted_by_note: true}), "exploratory");
S.tables = data; S.view = "tables"; renderTables();
const panel = $("#tables-view"), text = panel.textContent;
for (const word of ["探索性（非正式）", "批次说明（COHORT_NOTE.txt）：探索性试点（测试）", "A″ · 标签", "C · v4-pro",
  "观测 text_labels · 执行 deepseek-flash", "观测 text_labels · 执行 deepseek-flash · 审查 deepseek-flash",
  "观测 text_state（运行未记录，按代号） · 执行 deepseek-v4-pro · 审查 deepseek-flash",
  "观测 text_state（运行未记录，按代号） · 执行 deepseek-flash"]) assert.ok(text.includes(word), word);
assert.ok(!all(panel).some(n => n.className === "big-note warn" && n.textContent.includes("不符")));
// Legacy rows keep their single button; only v3 rows get the detail line.
const details = all(panel).filter(n => n.className === "muted cond-detail");
assert.equal(details.length, 4);
const table = data.tables[0], row = code => table.rows.find(r => r.condition === code);
const run = code => ({...row(code).run_details[0], condition: code});
assert.ok(orderedCompareURL(run("Clab"), run("Applab")).startsWith("/?left=" + encodeURIComponent("v3/open/Applab_ws_01")));
assert.ok(orderedCompareURL(run("C4"), run("Clab")).startsWith("/?left=" + encodeURIComponent("v3/open/Clab_ws_01")));
assert.ok(orderedCompareURL({id: "x", condition: "C · 标签"}, {id: "y", condition: "A″ · 标签"}).startsWith("/?left=y"));
selectTableCell(table, row("C4"), "runs");
const drill = all(panel).find(n => n.className === "drill-panel");
assert.ok(drill.textContent.includes("探索性（非正式） · C · v4-pro · 废液 · 开放式"));
assert.ok(drill.textContent.includes("并排 C · 标签 · Clab_ws_01"));
S.tables = {...data, tables: [{...table, cohort: "confirmatory", note: "确认批（测试）"}]}; renderTables();
const confirmed = $("#tables-view");
for (const word of ["确认批（预注册，分开报告）", "批次说明（COHORT_NOTE.txt）：确认批（测试）", "与正式运行、其他确认批分开报告，不合并"])
  assert.ok(confirmed.textContent.includes(word), word);
assert.ok(all(confirmed).some(n => n.className?.includes("b-confirmatory")));
assert.ok(all(confirmed).some(n => n.className === "big-note " && n.textContent.startsWith("确认批：")));
assert.ok(!all(confirmed).some(n => /\bb-(formal|exploratory)\b/.test(n.className || "")) && !confirmed.textContent.includes("探索性（非正式）"));
`, context);
'''  # noqa: E501
    result = subprocess.run([node, "-e", harness, str(CONSOLE / "web/app.js")],
        input=json.dumps(runstore.result_tables(tmp_path)), encoding="utf-8", text=True,
        capture_output=True, timeout=20, env=os.environ.copy())
    assert result.returncode == 0, result.stdout + result.stderr
