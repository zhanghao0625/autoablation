"""Validate one observation and publish a portable, read-only dossier."""
import csv
import io
import json
import re
from pathlib import Path
from urllib.parse import quote

from . import analysis, confirmation, evaluator, experiment, lineage, monitor, scheduler, workspace
from .design import EXPERIMENT_TYPES, experiment_types

UI = workspace.CHECKOUT / "dashboard"
NUMBERED_ROUND = re.compile(r"(?:r|round)([0-9]+)", re.IGNORECASE)


def render(payload):
    return _render_page({**payload, "experimentTypes": EXPERIMENT_TYPES},
                        ("measurement.js", "app.js"), "tree.js")


def _render_page(payload, scripts, tree=None):
    # The input is data, never JavaScript or HTML, including job failure messages.
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    ui = (UI / "index.html").read_text(encoding="utf-8")
    for tag, name in (("CSS", "style.css"), ("UI", "ui.js"), ("ICONS", "icons.svg")):
        ui = ui.replace("<!--"+tag+"-->", (UI / name).read_text(encoding="utf-8"))
    script = "\n".join((UI / name).read_text(encoding="utf-8") for name in scripts)
    return (ui.replace("<!--TREE-->", (UI / tree).read_text(encoding="utf-8") if tree else "")
            .replace("<!--JS-->", script).replace("<!--DATA-->", data))


def report_path(directory):
    return (workspace.goal_dir(directory) or Path(directory).resolve()) / "index.html"


def _newer_round(current, incoming):
    if current is None:
        return True
    old, new = current["plan"]["round"], incoming["plan"]["round"]
    if any(r["round"] == new for r in current["tree"]["rounds"][:-1]):
        return False
    if any(r["round"] == old for r in incoming["tree"]["rounds"][:-1]):
        return True
    before, after = NUMBERED_ROUND.fullmatch(old), NUMBERED_ROUND.fullmatch(new)
    if before and after and int(before[1]) != int(after[1]):
        return int(before[1]) < int(after[1])
    return (monitor.timepoint(incoming["state"]["generated_at"])
            >= monitor.timepoint(current["state"]["generated_at"]))


def _write_report(directory, *, measurement=None, experiment=None):
    goal = workspace.goal_dir(directory)
    output = report_path(directory)
    if goal is None:
        html = render(experiment) if experiment else _render_page(measurement, ("measurement.js",))
        workspace.write_text(output, html)
        return output

    project = experiment["plan"]["project"] if experiment else measurement["project"]
    index = goal / ".dashboard.json"
    with workspace.exclusive_run(goal, blocking=True):
        status = workspace.read_json(index) if index.exists() else {"project": project}
        if status["project"] != project:
            raise ValueError("统一看板与工作区已有项目不一致")
        if measurement is not None:
            status["measurement"] = measurement
        if experiment is not None:
            if _newer_round(status.get("experiment"), experiment):
                status["experiment"] = experiment
            elif measurement is None and output.is_file():
                return output
        if "experiment" in status:
            html = render({**status["experiment"], "measurement": status.get("measurement")})
        else:
            html = _render_page(status["measurement"], ("measurement.js",))
        workspace.write_json(index, status)
        workspace.write_text(output, html)
    return output


def measurement_report(request, record, directory, *, verified=False, note=None):
    """Render baseline observations. An imported report never changes research evidence."""
    directory = Path(directory).resolve()
    if (directory / "analysis.json").exists():
        raise ValueError("请选择基线测量目录，避免覆盖正式实验报告")
    if not isinstance(request, dict) or not isinstance(record, dict) or any(
            not isinstance(request.get(field), str) or not request[field]
            or request[field] != record.get(field) for field in ("project", "baseline")):
        raise ValueError("测量记录与研究输入的项目或基线不一致")
    seeds = record.get("train_seeds")
    if (not isinstance(seeds, list) or not seeds or
            any(type(seed) is not int or seed < 0 for seed in seeds) or len(set(seeds)) != len(seeds)):
        raise ValueError("基线测量需要有效且不重复的训练种子")
    values = record.get("metrics")
    if not isinstance(values, dict) or not values:
        raise ValueError("基线测量缺少数值指标")
    metrics = {}
    expected_seeds = {str(seed) for seed in seeds}
    for metric, stats in values.items():
        by_seed = stats.get("by_seed") if isinstance(stats, dict) else None
        if (not isinstance(by_seed, dict) or by_seed.keys() != expected_seeds
                or any(not analysis.valid_metric(metric, value) for value in by_seed.values())):
            raise ValueError(f"基线测量指标 {metric} 的数值或种子不一致")
        metrics[metric] = analysis.summarize_seeds(by_seed)
    ev = request.get("evaluation", {})
    if not isinstance(ev, dict):
        raise ValueError("基线报告的 evaluation 应为对象")
    groups = {k: ev.get(k, []) for k in ("primary", "checks", "descriptive")}
    if any(not isinstance(keys, list) or any(not isinstance(key, str) for key in keys)
           for keys in groups.values()):
        raise ValueError("报告的指标分组应为指标名列表")
    display = {k: ev.get(k, {}) for k in ("labels", "units")}
    if any(not isinstance(mapping, dict) or any(not isinstance(v, str) for v in mapping.values())
           for mapping in display.values()):
        raise ValueError("指标名称和单位应为文本映射")
    training = record.get("training", {})
    details = directory / "details.html"
    link = (quote(details.relative_to(report_path(directory).parent).as_posix())
            if details.is_file() and not details.is_symlink() else None)
    report = {
        "project": request["project"], "objective": request.get("objective", ""), "baseline": request["baseline"],
        "seeds": seeds, "iterations": training.get("iterations") if isinstance(training, dict) else None,
        "metrics": metrics, "groups": groups, **display,
        "verified": verified, "note": note, "supplement": link,
    }
    return _write_report(directory, measurement=report)


def metric_csv(plan, state):
    buf = io.StringIO()
    out = csv.writer(buf)
    types = state["experiment_types"]
    out.writerow(["project","round","variant","seed","checkpoint","metric","value","unit","origin",
                  "experiment_type"])
    ev = plan["evaluation"]
    for row in state.get("rows", []):
        for metric, value in row.items():
            if metric in ("variant", "seed") or type(value) not in (int, float):
                continue
            unit = ev.get("units", {}).get(metric, "%" if metric.endswith("_pct") else "")
            orig = f"jobs/{row['variant']}-s{row['seed']}/metrics.json"
            out.writerow([plan["project"],plan["round"],row["variant"],row["seed"],
                          ev.get("checkpoint",""),metric,value,unit,orig,types.get(row["variant"], "")])
    return buf.getvalue()


def _decision(plan, context, summary, directory, executed):
    """Only a run can commit a decision. A local snapshot must replay that decision."""
    if executed:
        decision = confirmation.decide(plan, context, summary, directory, execute=True)
        return experiment.promote(plan, decision, directory)
    record = directory / "baseline.json"
    if record.is_file():
        return confirmation.verify_previous(directory, plan, evaluator.read_record(record), summary=summary)
    jobs = directory / "confirmation" / "jobs.json"
    if jobs.is_file():
        if monitor.waiting_for_resources(evaluator.read_record(jobs)):
            raise scheduler.ResourcesPending("独立复评等待 GPU 资源")
        # Re-read the failed attempt to keep the original error on every refresh.
        confirmation.decide(plan, context, summary, directory)
    raise ValueError("尚无基线决策，请核对运行状态后接续原实验")


def publish(plan, raw, directory, next_check=None, *, tree=None, note=None, executed=False):
    directory = Path(directory)
    local = raw is None
    if local:
        raw = monitor.local_state(directory)
        if all(job["stage"] == "completed" for job in raw["jobs"]):
            try:
                raw.update(rows=evaluator.collect(plan, directory), verified=True)
            except (ValueError, OSError) as exc:
                raw.update(verified=False, validation_error=str(exc))
    elif executed or (directory / "manifest.json").exists():
        raise ValueError("外部重放请写入独立目录，保护实际运行记录")
    state = monitor.summarize(plan, raw, next_check)
    types = experiment_types(plan, (tree or {}).get("spec"))
    state["experiment_types"] = types
    for job in state["jobs"]:
        job.pop("experiment_type", None)
        if job["variant"] in types:
            job["experiment_type"] = types[job["variant"]]
    # Enrich only the analysis input. The pinned plan must still match on resume.
    annotated = {**plan, "experiment_types": types} if types else plan
    summary = analysis.analyze(annotated, state.get("rows", []))
    confirmed = (state.get("verified") is True and not state.get("validation_error")
                 and state["evaluated"] == len(state["jobs"]))
    if not confirmed:
        summary.update(complete=False, groups={}, contrasts=[])
        summary["errors"].insert(0, state.get("identity_warning") or "运行与评测尚未全部核验。")
    if state.get("validation_error"):
        summary["errors"].insert(0,state["validation_error"])
    state.pop("decision", None)
    study = plan.get("execution", {}).get("experiment")
    if local and study and summary["complete"]:
        try:
            decision = _decision(plan, tree, summary, directory, executed)
            state["decision"] = summary["decision"] = decision
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            problem = f"基线复核未完成 · {exc}"
            state.update(verified=False, validation_error=problem,
                         waiting_for_resources=isinstance(exc, scheduler.ResourcesPending))
            summary.update(complete=False, errors=[problem])
    state["complete"] = summary["complete"]
    report = analysis.render_report(annotated, summary)
    journal = directory / "研究进度.md"
    text = journal.read_text(encoding="utf-8") if journal.exists() else ""
    entry = f"\n## {monitor.now()}\n\n{note.strip()}\n" if note and note.strip() else ""
    text += entry
    public_plan = {k:v for k,v in plan.items() if k!="execution"}
    tree = lineage.build(plan, state, summary, tree, journal=text)
    if "decision" in state:
        decision = tree["rounds"][-1]["decision"] = state["decision"]
        report += f"\n## 基线决策\n\n{decision['reason']}。\n"
        check = decision.get("confirmation")
        if check:
            report += f"\n独立种子 {check['seeds']} · {check['candidate']} · {check['evidence']}\n"
            for key, diff in check["deltas"].items():
                report += f"- {key} 配对差 {diff:+.5g}\n"
    payload = {"plan":public_plan,"tree":tree,"state":state,"summary":summary,"journal":text,"report":report}
    if not (directory/"plan.json").exists():
        workspace.write_json(directory/"plan.json",plan)
    if entry:
        with journal.open("a", encoding="utf-8") as log:
            log.write(entry)
    workspace.write_json(directory/"status.json",state)
    workspace.write_json(directory/"analysis.json",summary)
    workspace.write_json(directory/"tree.json",tree)
    workspace.write_text(directory/"metrics.csv",metric_csv(plan,state))
    workspace.write_text(directory/"report.md",report)
    _write_report(directory, experiment=payload)
    return state
