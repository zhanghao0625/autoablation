"""Derive paired candidates from a reviewed handoff, with optional parameter screening."""
import shutil
import tempfile
from copy import deepcopy
from pathlib import Path

from . import analysis, design, effects, evaluator, lineage, research, search, workspace
from .research import successor


def materialize(plan, variant, folder):
    """Apply only this arm's changes to a fresh baseline copy."""
    study = plan["execution"].get("experiment")
    if study is None:
        return plan["variants"][variant]
    keys = [] if variant == plan["baseline"] else study["modules"][variant]
    params, files = research.inputs(study["parameters"], study["changes"], keys)
    research.apply_files(folder, files)
    return {"source": "train", **params}


def digest(plan):
    """Bind every executable field, independent of the location of the source copy."""
    normalized = deepcopy(plan)
    execution = normalized["execution"]
    execution["source"] = "source"
    execution["experiment"].pop("digest", None)
    return workspace.plan_digest(normalized)


def _plan(packet, rows=None, *, pilot=False):
    request = packet["settings"]
    base = request["baseline"]
    design.check_seeds(request)
    groups, changes, points, steps, costs = search.expand(packet, rows, pilot=pilot)
    plan = deepcopy(request)
    plan.pop("need", None)
    directions = plan.pop("directions")
    plan.update(variants={}, contrasts=[], experiment_types={}, hypotheses={})
    study = {"parameters": packet["parameters"], "changes": changes, "modules": {},
             "directions": directions, "source_digest": packet["source_digest"],
             "context_digest": lineage.context_digest(packet["context"]),
             "targets": {key: group["metric"] for key, group in groups.items()},
             "research_digest": workspace.plan_digest(packet), "groups": points}
    if packet.get("research", {}).get("pilot_digest"):
        study["pilot_digest"] = packet["research"]["pilot_digest"]
    if pilot:
        plan.pop("confirmation_seeds", None)
        plan["training"]["iterations"] = steps
        study.update(pilot=True, projected_budget=costs["round"])
    elif rows is not None:
        study.update(spent=costs["pilot"], screen_digest=workspace.plan_digest(rows))
    plan["execution"].update(source="source", experiment=study)
    spec = dict(project=plan["project"], round=plan["round"], need=request.get("need", plan["objective"]),
                directions=directions, needs={base: "复测本轮基线"})
    # A sweep shares one hypothesis. Each value is compared to the same control.
    factors = {name: False for name in groups}
    plan["variants"][base] = {"source": "train", **factors}
    refs = {}
    for name, group in groups.items():
        keys = group["changes"]
        study["modules"][name] = keys
        kind = group["type"]
        plan["experiment_types"][name] = kind
        plan["variants"][name] = {"source": "train", **factors, name: True}
        spec["needs"][name] = group.get("need", "检验 " + "、".join(changes[k]["label"] for k in keys))
        module = points[name]["module"] if name in points else name
        ref = refs.setdefault(module, f"H{len(refs) + 1}")
        plan["hypotheses"][ref] = group["hypothesis"]
        plan["contrasts"].append({"kind": "sensitivity" if kind == "sensitivity" else "replacement",
                                  "hypothesis": ref, "weights": {name: 1, base: -1}})
    study["digest"] = digest(plan)
    check = design.review(plan)
    if not check["ok"]:
        raise ValueError(" / ".join(check["errors"]))
    spec.update(packet["context"])
    return plan, spec


def _pilot(packet, path):
    plan, _ = _plan(packet, pilot=True)
    plan["execution"]["source"] = str(path.resolve().parent / "source")
    return plan


def _selection(packet, plan, out):
    rows = evaluator.collect(plan, out)
    result = analysis.analyze(plan, rows)
    if not result["complete"]:
        raise ValueError("筛选证据不完整 " + " / ".join(result["errors"]))
    formal, _ = _plan(packet, rows)
    points = plan["execution"]["experiment"]["groups"]
    return {"rows": rows, "points": points, "budget": search.budget(formal),
            "kept": [k for k in points if k in formal["variants"]],
            "pruned": [k for k in points if k not in formal["variants"]]}


def screen(path, out, execute=False):
    """Evaluate a short paired rung without ever publishing a baseline."""
    from . import scheduler

    packet = research.checked(path)
    plan = _pilot(packet, path)
    jobs = scheduler.run_plan(plan, out, execute=execute, _internal=True)
    if not execute:
        return {"dry_run": True, "jobs": [j["id"] for j in jobs], "pilot_budget": search.budget(plan),
                "points": plan["execution"]["experiment"]["groups"],
                "budget": plan["execution"]["experiment"]["projected_budget"]}
    result = _selection(packet, plan, out)
    workspace.write_json(out / "screen.json", result)
    return {k: result[k] for k in ("kept", "pruned", "budget")}


def candidates(path, out, screen=None):
    packet = research.checked(path)
    rows = None
    if screen is not None:
        # Recheck executed attempts, sample identity and selection before spending the full budget.
        result = _selection(packet, _pilot(packet, path), screen)
        if result != research._read(screen / "screen.json"):
            raise ValueError("筛选记录与实际评测不符")
        rows = result["rows"]
    plan, spec = _plan(packet, rows)
    out = out.resolve()
    if out.exists() or out.is_relative_to(path.parent.resolve()):
        raise ValueError("请为候选计划指定研究目录以外的新目录")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp)
        shutil.copytree(path.parent / "source", root / "source", symlinks=True)
        if research._digest(root / "source") != packet["source_digest"]:
            raise ValueError("研究基线发生变化")
        workspace.write_json(root / "research.json", packet)
        shutil.copyfile(path.parent / "review.json", root / "review.json")
        if rows is not None:
            workspace.write_json(root / "screen.json", result)
        workspace.write_json(root / "plan.json", plan)
        workspace.write_json(root / "plan.tree.json", spec)
        root.rename(out)
    return plan["execution"]["experiment"]["modules"]


def verify(plan, plan_path):
    """Re-derive the approved plan from its frozen handoff, before any dispatch."""
    root = Path(plan_path).resolve().parent
    execution = plan.get("execution", {})
    if "experiment" not in execution:
        if (root / "research.json").exists() and (root / "review.json").exists():
            raise ValueError("研究计划丢失模块记录")
        return
    if not design._text(execution.get("source")):
        raise ValueError("计划需要研究源码目录")
    source = (root / execution["source"]).resolve()
    if source != root / "source":
        # An existing run stores the absolute path to the original frozen design.
        if not (root / "manifest.json").is_file() or source.name != "source":
            raise ValueError("计划引用了其他研究源码")
        root = source.parent
    packet = research._read(root / "research.json")
    receipt = research._read(root / "review.json")
    if (receipt.get("verified") is not True or receipt.get("research_digest") != workspace.plan_digest(packet)
            or research._digest(source) != packet["source_digest"]):
        raise ValueError("候选计划的研究输入已变化")
    rows = research._read(root / "screen.json")["rows"] if (root / "screen.json").exists() else None
    if rows is not None and workspace.plan_digest(rows) != execution["experiment"].get("screen_digest"):
        raise ValueError("候选生成后筛选结果发生变化")
    expected, _ = _plan(packet, rows)
    if (list(plan["variants"]) != list(expected["variants"])
            or plan["execution"]["experiment"] != expected["execution"]["experiment"]
            or digest(plan) != digest(expected)):
        raise ValueError("计划与核对过的研究交付不一致，请重新生成候选")


def choose(plan, tree, summary):
    """All arms share a control. Rank only eligible improvements by declared priority."""
    study = plan["execution"]["experiment"]
    ev = plan["evaluation"]
    metrics = ev["primary"] + ev.get("checks", [])
    current = tree["spec"]
    state = {"verified": True, "complete": True}
    candidates = [v for v in plan["variants"] if v != plan["baseline"]
                  and effects.assess(plan, state, summary, v, study["directions"])["effect"] == "better"]

    def rank(name):
        values = summary["groups"][name]

        def loss(key):
            direction = study["directions"][key]
            if direction == "one":
                xs = values[key]["by_seed"].values()
                return sum(abs(x - 1) for x in xs) / len(xs)
            return values[key]["mean"] * (1 if direction == "min" else -1)
        return tuple(loss(k) for k in metrics)

    winner = min(candidates, key=rank) if candidates else plan["baseline"]
    origin = (current.get("parent") or {}).get("round", plan["round"])
    return {"before": plan["baseline"], "after": winner, "eligible": candidates,
            "priority": metrics, "origin_round": plan["round"] if candidates else origin}


def promote(plan, decision, root):
    """Publish a new local snapshot without editing the research or baseline working trees."""
    name = decision["after"]
    target = root / "baseline"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        path = Path(tmp) / "code"
        shutil.copytree(root / "source", path, symlinks=True)
        if research._digest(path) != plan["execution"]["experiment"]["source_digest"]:
            raise ValueError("基线快照与拆分时不一致")
        params = materialize(plan, name, path)
        params.pop("source")
        digest = research._digest(path)
        if target.exists():
            if research._digest(target) != digest:
                raise ValueError("已有基线快照不符，拒绝覆盖")
        else:
            path.rename(target)
    record = dict(project=plan["project"], round=plan["round"], variant=name,
                  origin_round=decision["origin_round"], parameters=params, source_digest=digest,
                  plan_digest=workspace.plan_digest(plan), decision=decision)
    workspace.write_json(root / "baseline.json", record)
    return decision
