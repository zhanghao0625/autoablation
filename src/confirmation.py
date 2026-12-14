"""Re-evaluate just the provisional winner against its baseline on withheld seeds."""
from copy import deepcopy

from . import analysis, effects, evaluator, experiment, lineage, scheduler, workspace


def _paired(plan, root, winner, execute):
    pair = deepcopy(plan)
    seeds = pair["train_seeds"] = pair.pop("confirmation_seeds")
    pair["variants"] = {k: pair["variants"][k] for k in (pair["baseline"], winner)}
    pair["execution"]["source"] = str((root / "source").resolve())
    directory = root / "confirmation"
    if execute:
        scheduler.run_plan(pair, directory, execute=True, _internal=True)
    rows = evaluator.collect(pair, directory)
    directions = pair["execution"]["experiment"]["directions"]
    groups = {arm: {key: analysis.summarize_seeds(
        {r["seed"]: r[key] for r in rows if r["variant"] == arm})
        for key in directions} for arm in pair["variants"]}
    result = effects.assess(pair, {"verified": True, "complete": True},
                            {"groups": groups, "complete": True}, winner, directions)
    if result["effect"] == "pending":
        raise ValueError("独立复评结果不完整")
    return dict(seeds=seeds, candidate=winner, **result)


def decide(plan, tree, summary, root, *, execute=False):
    selected = experiment.choose(plan, summary)
    base, winner = selected["before"], selected["after"]
    if winner == base:
        reason = "没有达到改善条件的候选"
    elif len(plan["train_seeds"]) < 2:
        reason = "正式训练只有一个种子，无法估计波动"
    elif not plan.get("confirmation_seeds"):
        reason = "未预留独立复评种子"
    else:
        outcome = _paired(plan, root, winner, execute)
        selected["confirmation"] = outcome
        if outcome["effect"] == "better":
            selected.update(origin_round=plan["round"], reason=f"基线 {base} → {winner}，独立复评通过")
            return selected
        reason = f"{winner} 独立复评未通过，{outcome['evidence']}"
    selected.update(after=base, origin_round=(tree["spec"].get("parent") or {}).get(
        "round", plan["round"]), reason=f"保留基线 {base}，{reason}")
    return selected


def _verify_tree(plan, tree, summary):
    """Earlier rounds are pinned in the plan. Replay the last round from receipts."""
    study = plan["execution"]["experiment"]
    if not isinstance(tree, dict):
        raise ValueError("上轮实验树格式错误")
    rounds, spec = tree.get("rounds"), tree.get("spec")
    if (not isinstance(rounds, list) or not rounds or not isinstance(rounds[-1], dict)
            or not isinstance(spec, dict) or "history" in spec
            or tree.get("project") != plan["project"] or spec.get("project") != plan["project"]
            or spec.get("round") != plan["round"] or spec.get("directions") != study["directions"]
            or tree.get("goal") != (spec.get("goal") or plan["objective"])
            or lineage.context_digest(dict(spec, history=rounds[:-1])) != study["context_digest"]):
        raise ValueError("上轮实验树的历史、父方案或研究依据与计划不一致")
    context = {**tree, "rounds": rounds[:-1]}
    expected = lineage.build(plan, {"verified": True, "complete": True, "jobs": []},
                             summary, context)["rounds"][-1]
    if "metric_display" not in rounds[-1]:  # Older snapshots did not record units.
        expected.pop("metric_display", None)

    # Timestamps and the research journal are editable. The decision is replayed separately.
    def evidence(item):
        return workspace.plan_digest({k: v for k, v in item.items()
                                      if k not in ("decision", "started_at", "progress_summary", "progress_note")})

    if evidence(expected) != evidence(rounds[-1]):
        raise ValueError("上轮实验树与计划或原始评测不一致")


def verify_previous(root, plan, record, *, tree=None, summary=None):
    """Recheck receipts, reusing the current local evaluation only within a snapshot."""
    if tree is None:
        tree = evaluator.read_record(root / "tree.json")
    if summary is None:
        summary = analysis.analyze(plan, evaluator.collect(plan, root))
    saved = evaluator.read_record(root / "analysis.json")
    if (not isinstance(record, dict) or not isinstance(record.get("parameters"), dict)
            or not isinstance(saved, dict) or not summary["complete"] or saved.get("complete") is not True
            or workspace.plan_digest(summary["groups"]) != workspace.plan_digest(saved.get("groups"))):
        raise ValueError("上轮分析与原始评测不一致")
    _verify_tree(plan, tree, summary)
    decision = decide(plan, tree, summary, root)
    digest = workspace.plan_digest(decision)
    if (record["project"] != plan["project"] or record["round"] != plan["round"]
            or record["variant"] != decision["after"] or record["origin_round"] != decision["origin_round"]
            or record["plan_digest"] != workspace.plan_digest(plan)
            or any(workspace.plan_digest(d.get("decision")) != digest
                   for d in (record, saved, tree["rounds"][-1]))):
        raise ValueError("上轮分析或基线决策与原始评测不一致")
    source = workspace.fingerprint(root / "baseline")
    if workspace.plan_digest(source) != record["source_digest"]:
        raise ValueError("上一轮基线源码已变化")
    actual = workspace.plan_digest([source, {"source": "train", **record["parameters"]}])
    if "source" in record["parameters"] or evaluator._expected_digest(plan, root, record["variant"]) != actual:
        raise ValueError("上轮入选版本与原始候选不一致")
    return record["decision"]
