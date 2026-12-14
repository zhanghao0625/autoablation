"""Bounded, paired parameter search. Pilot evidence can prune but never promote."""
from copy import deepcopy
from math import isfinite

from . import effects, research


def _cost(plan, count, steps, spent=None):
    if spent is None:
        spent = {}
    if (not isinstance(spent, dict) or spent.keys() - {"runs", "iterations"}
            or any(type(x) is not int or x < 0 for x in spent.values())):
        raise ValueError("筛选预算记录无效")
    retries = plan.get("execution", {}).get("max_retries", 0)
    if type(retries) is not int or retries < 0:
        raise ValueError("max_retries 应为非负整数")
    return {"runs": count + spent.get("runs", 0),
            "iterations": count * steps * (1 + retries) + spent.get("iterations", 0)}


def _check(plan, cost):
    for key, value in cost.items():
        name = "max_" + key
        resources = plan.get("resources", {})
        if name in resources and (type(resources[name]) is not int or resources[name] < value):
            raise ValueError(f"需要 {value} {key}，超过 resources.{name} 预算")
    return cost


def budget(plan):
    """Worst-case round budget, with a single confirmation pair and any pilot."""
    count = sum(v["source"] == "train" for v in plan["variants"].values())
    runs = count * len(plan["train_seeds"]) + 2 * len(plan.get("confirmation_seeds", []))
    spent = plan.get("execution", {}).get("experiment", {}).get("spent")
    return _check(plan, _cost(plan, runs, plan["training"]["iterations"], spent))


def _values(packet, group, change):
    values = group.get("values")
    if (group["type"] != "sensitivity" or len(group["changes"]) != 1 or change["kind"] != "sensitivity"
            or not isinstance(values, list) or not values
            or any(type(v) not in (int, float) or not isfinite(v) for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("values 只适用于单个数值参数，取值须有限且不重复")
    if "parameter" in change:
        before, target = packet["parameters"][change["parameter"]], change["value"]
    else:
        before, target = change["before"], float(research._NUMBER.match(change["lines"][0])[2])
    if target == before or target not in values:
        raise ValueError("values 须包含研究交付的修改值")
    return {i: v for i, v in enumerate(values, 1) if v != before}, target


def _point(change, value):
    if "parameter" in change:
        if change["value"] != value:
            change["value"] = value
    else:
        line = change["lines"][0]
        match = research._NUMBER.match(line)
        if float(match[2]) != value:
            change["lines"] = [line[:match.start(2)] + str(value) + line[match.end(2):]]
    change["label"] = change["label"].rsplit(" → ", 1)[0] + " → " + str(value)
    return change


def _screen_grid(plan, sweeps, ordinary):
    """Reserve full runs first. Spend spare pilot slots fairly across modules."""
    if not isinstance(plan.get("train_seeds"), list):
        raise ValueError("需要训练种子")
    seeds = len(plan["train_seeds"])
    confirmation = plan.get("confirmation_seeds", [])
    if (not seeds or not isinstance(confirmation, list)
            or any(type(s) is not int or s < 0 or s in plan["train_seeds"] for s in confirmation)
            or len(confirmation) != len(set(confirmation))):
        raise ValueError("请检查正式训练及独立复评的种子")
    count = ordinary + 1 + sum(x["keep"] for x in sweeps.values())
    final = _cost(plan, count * seeds + 2 * len(plan.get("confirmation_seeds", [])),
                  plan["training"]["iterations"])
    _check(plan, final)
    steps = next(iter(sweeps.values()))["iterations"]
    limits = plan["resources"]
    # One pilot control shared by every group. Each extra arm must fit all seeds.
    slots = sum(len(x["values"]) for x in sweeps.values())
    unit = _cost(plan, seeds, steps)
    for key in unit:
        if "max_" + key in limits:
            slots = min(slots, (limits["max_" + key] - final[key]) // unit[key] - 1)
    if slots < sum(x["keep"] + 1 for x in sweeps.values()):
        raise ValueError("预算不足以覆盖筛选和正式训练，请减少 keep 或提高 max_runs / max_iterations")
    # Allocate enough for every group to prune, then distribute spare slots evenly.
    for x in sweeps.values():
        x["slots"] = x["keep"] + 1
        slots -= x["slots"]
    while slots:
        for x in sweeps.values():
            if slots and x["slots"] < len(x["values"]):
                x["slots"] += 1
                slots -= 1
    for x in sweeps.values():
        values = set(x["values"].values())
        if x["slots"] < len(values):
            # Start at the reviewed point. Each next point fills the largest uncovered gap.
            chosen = {x["target"]}
            distances = {v: abs(v - x["target"]) for v in values}
            while len(chosen) < x["slots"]:
                point = max(distances, key=lambda v: (distances[v], v))
                chosen.add(point)
                distances = {v: min(d, abs(v - point)) for v, d in distances.items()}
            values = chosen
        x["points"] = values
    cost = _cost(plan, (1 + sum(len(x["points"]) for x in sweeps.values())) * seeds, steps)
    total = _check(plan, {k: final[k] + cost[k] for k in cost})
    return steps, {"pilot": cost, "round": total}


def _rank(plan, rows, metric):
    """Use the final paired checks. Resolve ties on the module's declared metric."""
    groups = {}
    for row in rows:
        arm = groups.setdefault(row["variant"], {})
        for key in plan["directions"]:
            arm.setdefault(key, {"by_seed": {}})["by_seed"][str(row["seed"])] = row[key]
    summary = {"groups": groups, "complete": True}
    state = {"complete": True, "verified": True}

    def rank(name):
        result = effects.assess(plan, state, summary, name, plan["directions"], target=metric)
        if result["effect"] == "pending":
            raise ValueError("筛选指标不完整")
        priority = {"better": 0, "neutral": 1, "mixed": 2, "worse": 2}
        return priority[result["effect"]], -result["paired_stats"][metric]["gain"], name

    return rank


def expand(packet, rows=None, *, pilot=False):
    """Generate only approved, one-factor variants, with stable IDs across rungs."""
    plan = packet["settings"]
    groups, changes, points, sweeps, grids = {}, {}, {}, {}, {}
    for name, group in packet["modules"].items():
        if group.get("reject_reason"):
            continue
        keys = group["changes"]
        if "values" not in group and "search" not in group:
            if not pilot:
                groups[name] = group
                changes.update({k: packet["changes"][k] for k in keys})
            continue
        change = packet["changes"][keys[0]]
        values, target = _values(packet, group, change)
        grids[name] = (group, values, change)
        if "search" in group:
            cfg = group["search"]
            if (not isinstance(cfg, dict) or set(cfg) != {"keep", "iterations"}
                    or any(type(x) is not int or x < 1 for x in cfg.values())
                    or cfg["keep"] >= len(values) or type(plan["training"]["iterations"]) is not int
                    or cfg["iterations"] >= plan["training"]["iterations"]):
                raise ValueError("search 需设定更短的 iterations 和小于非基线取值数的 keep")
            sweeps[name] = dict(cfg, values=values, target=target)
    steps, costs = None, {}
    if sweeps:
        if len({x["iterations"] for x in sweeps.values()}) != 1:
            raise ValueError("同轮筛选应使用一致的 search.iterations")
        if not pilot and rows is None:
            raise ValueError("请先执行 screen，再用 candidates --screen 引用核验结果")
        ordinary = sum(not g.get("reject_reason") and n not in grids for n, g in packet["modules"].items())
        ordinary += sum(len(v) for n, (_, v, _) in grids.items() if n not in sweeps)
        steps, costs = _screen_grid(plan, sweeps, ordinary)
    elif pilot or rows is not None:
        raise ValueError("未声明 search，不能进行提前筛选")
    history = packet.get("context", {}).get("history", [])
    reserved = set(packet["modules"]) | {plan["baseline"]}
    reserved.update(arm["id"] for item in history for arm in item["arms"])
    for name, (group, values, change) in grids.items():
        sweep = sweeps.get(name)
        if pilot and not sweep:
            continue
        # Allocate IDs before pruning so that pilot and formal jobs agree.
        prefix = f"{name}_r{len(history)+1:02d}" if history else name
        candidates = {}
        for i, value in values.items():
            arm = stem = f"{prefix}_{i:02d}"
            suffix = 1
            while arm in reserved:
                suffix += 1
                arm = f"{stem}_{suffix}"
            reserved.add(arm)
            if not sweep or value in sweep["points"]:
                candidates[arm] = value
        if sweep and not pilot:
            rank = _rank(plan, rows, group["metric"])
            candidates = {k: candidates[k] for k in sorted(candidates, key=rank)[:sweep["keep"]]}
        for arm, value in candidates.items():
            key = f"{group['changes'][0]}@{arm}"
            if key in packet["changes"]:
                raise ValueError(f"参数候选编号冲突 {arm}")
            groups[arm] = dict(group, changes=[key])
            changes[key] = _point(deepcopy(change), value)
            points[arm] = {"module": name, "value": value}
    if not groups:
        raise ValueError("没有通过研究审查的候选，不启动实验")
    order = {name: i for i, name in enumerate(packet["modules"])}
    ordered = sorted(groups, key=lambda name: order[points[name]["module"] if name in points else name])
    return {name: groups[name] for name in ordered}, changes, points, steps, costs
