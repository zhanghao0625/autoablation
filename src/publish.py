"""Validate one observation and publish a portable, read-only dossier."""
import csv
import io
import json
from pathlib import Path

from . import analysis, confirmation, evaluator, experiment, lineage, monitor, scheduler, workspace
from .design import EXPERIMENT_TYPES, experiment_types

UI = workspace.CHECKOUT / "dashboard"


def render(payload):
    # The input is data, never JavaScript or HTML, including job failure messages.
    payload = {**payload, "experimentTypes": EXPERIMENT_TYPES}
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    ui = (UI / "index.html").read_text(encoding="utf-8")
    for tag, name in (("CSS", "style.css"), ("JS", "app.js"), ("ICONS", "icons.svg")):
        ui = ui.replace("<!--"+tag+"-->", (UI / name).read_text(encoding="utf-8"))
    return ui.replace("<!--TREE-->", (UI/"tree.js").read_text(encoding="utf-8")).replace("<!--DATA-->", data)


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
    html = render({"plan":public_plan,"tree":tree,"state":state,"summary":summary,"journal":text,"report":report})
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
    workspace.write_text(directory/"index.html",html)
    return state
