"""Validate one observation and publish a portable, read-only dossier."""
import csv
import io
import json
from copy import deepcopy
from pathlib import Path

from . import analysis, effects, lineage, monitor, workspace
from .workspace import write_text as save

UI = Path(__file__).resolve().parents[2] / "dashboard"


def render(payload):
    # The input is data, never JavaScript or HTML, including job failure messages.
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    ui = (UI / "index.html").read_text(encoding="utf-8")
    for tag, name in (("CSS", "style.css"), ("JS", "app.js"), ("ICONS", "icons.svg")):
        ui = ui.replace("<!--"+tag+"-->", (UI / name).read_text(encoding="utf-8"))
    return ui.replace("<!--TREE-->", (UI/"tree.js").read_text(encoding="utf-8")).replace("<!--DATA-->", data)


def paired_report(plan, state):
    """Each pair has its own matched subset. Never form interactions from these."""
    subset = deepcopy(plan)
    ev = subset["evaluation"]
    factors = ev["primary"]
    ev["primary"], ev["checks"] = ev["checks"], []
    summary = analysis.analyze(subset, state.get("rows", []))
    summary["scope"] = "全样本常规指标。连续性按各自配对的共同有效轨迹单独分析。"
    paired = {}
    baseline = plan["baseline"]
    for arm in plan["variants"]:
        if arm == baseline:
            continue
        # Direct paired deltas only. A diagonal across two factors is descriptive.
        try:
            seeds = plan["train_seeds"]
            pairs = effects.matched_rows(state.get("continuity", []), (arm, baseline), seeds, factors)
            paired[arm] = {
                metric: analysis.summarize_seeds({
                    seed: pairs[arm, seed][metric] - pairs[baseline, seed][metric] for seed in seeds
                }) for metric in factors
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            # Keep the other pairs for diagnosis without marking the round complete.
            continue
    summary["paired"] = paired
    return subset, summary


def metric_csv(plan, state):
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(["project","round","variant","seed","pair","checkpoint","metric","value","unit","n","origin"])
    for key in ("rows", "continuity"):
        for row in state.get(key, []):
            pair = row.get("pair","")
            if pair and pair not in plan["variants"]:
                continue
            for metric, value in row.items():
                if metric in ("variant","seed","pair") or type(value) not in (int,float):
                    continue
                unit = next((u for suffix,u in [("_pct","%"),("_mm","mm"),("_rad_s","rad/s"),
                            ("_m_s","m/s"),("_s_p50","s"),("_s_mean","s"),("_s","s")]
                            if metric.endswith(suffix)), "")
                orig = f"jobs/{row['variant']}-s{row['seed']}/metrics.json"
                if plan.get("adapter")=="partymimic":
                    orig = "diagnostic/continuity18.csv" if pair else (
                        "diagnostic/baseline-per-seed.csv" if row["variant"]==plan["baseline"] else "per-seed.csv")
                out.writerow([plan["project"],plan["round"],row["variant"],row["seed"],pair,
                              plan["evaluation"].get("checkpoint",""),metric,value,unit,row.get("valid",""),orig])
    return buf.getvalue()


def publish(plan, raw, directory, next_check=None, *, tree=None, note=None):
    directory = Path(directory)
    state = monitor.summarize(plan, raw, next_check)
    is_vbot = plan.get("adapter") == "partymimic"
    if is_vbot:
        scoped, summary = paired_report(plan, state)
    else:
        scoped, summary = plan, analysis.analyze(plan, state.get("rows", []))
    confirmed = (state.get("verified") is True and not state.get("validation_error")
                 and state["evaluated"] == len(state["jobs"]))
    if not confirmed:
        summary.update(complete=False, groups={}, contrasts=[], paired={})
        summary["errors"].insert(0, "运行与评测尚未全部核验。")
    if state.get("validation_error"):
        summary["errors"].insert(0,state["validation_error"])
    if confirmed and is_vbot and len(summary["paired"]) < len(plan["variants"])-1:
        summary["complete"] = False
        summary["errors"].append("连续性配对缺失或无效。")
    state["complete"] = summary["complete"]
    report = analysis.render_report(scoped, summary)
    if is_vbot:
        report += "\n## 连续性配对\n\n" + summary["scope"] + " 不同配对不合并计算交互。\n"
        for name, metrics in summary.get("paired",{}).items():
            report += f"\n### {name} − {plan['baseline']}\n\n"
            for key, value in metrics.items():
                sd = "—" if value["sd"] is None else f"{value['sd']:.4g}"
                report += f"- {key}　平均差 {value['mean']:.4g}，样本标准差 {sd}\n"
    journal = directory / "研究进度.md"
    text = journal.read_text(encoding="utf-8") if journal.exists() else ""
    entry = f"\n## {monitor.now()}\n\n{note.strip()}\n" if note and note.strip() else ""
    text += entry
    public_plan = {k:v for k,v in plan.items() if k!="execution"}
    tree = lineage.build(plan, state, summary, tree, journal=text)
    html = render({"plan":public_plan,"tree":tree,"state":state,"summary":summary,"journal":text,"report":report})
    if not (directory/"plan.json").exists():
        workspace.write_json(directory/"plan.json",plan)
    if entry:
        with journal.open("a", encoding="utf-8") as log:
            log.write(entry)
    workspace.write_json(directory/"status.json",state)
    workspace.write_json(directory/"analysis.json",summary)
    workspace.write_json(directory/"tree.json",tree)
    save(directory/"metrics.csv",metric_csv(plan,state))
    save(directory/"report.md",report)
    save(directory/"index.html",html)
    return state
