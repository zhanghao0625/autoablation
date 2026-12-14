"""Build the chronological task tree without changing the pinned training plan."""
import json
import re
from copy import deepcopy
from math import isfinite
from pathlib import Path

from . import monitor
from .effects import assess


def _check(condition, message):
    if not condition:
        raise ValueError("实验树 · " + message)


def _text(value):
    return isinstance(value, str) and value.strip()


def _read(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    _check(isinstance(data, dict), f"{path.name} 应为 JSON 对象")
    return data


def _validated(rounds):
    """A parent is an earlier (round, variant), never the previous row by default."""
    # Fill optional fields on a copy so replay cannot edit the imported tree.
    rounds = deepcopy(rounds)
    seen = {}
    previous = None
    for item in rounds:
        _check(isinstance(item, dict), "回合格式错误")
        key = item.get("round")
        _check(_text(key) and key not in seen, "轮次为空或重复")
        _check(_text(item.get("need")), f"{key} 缺少改善需求")
        for field in ("progress_note", "progress_summary"):
            _check(isinstance(item.get(field, ""), str), f"{key} 的 {field} 应为文本")
        goals = item.setdefault("user_goals", [])
        _check(isinstance(goals, list), f"{key} 用户目标应为列表")
        for goal in goals:
            _check(isinstance(goal, dict) and _text(goal.get("text")), f"{key} 用户目标缺少文本")
            _check(goal.setdefault("status", "active") in ("active", "pending"),
                   f"{key} 用户目标状态无效")
            if "recorded_at" in goal:
                _check(_text(goal["recorded_at"]), f"{key} 用户目标记录时间格式错误")
                monitor.timepoint(goal["recorded_at"])
        hypotheses = item.setdefault("hypotheses", {})
        _check(isinstance(hypotheses, dict) and all(_text(k) and _text(v) for k, v in hypotheses.items()),
               f"{key} 研究假设应包含非空编号和文本")
        if item.get("started_at") is not None:
            _check(_text(item["started_at"]), f"{key} 启动时间格式错误")
            start = monitor.timepoint(item["started_at"])
            _check(previous is None or previous <= start, f"{key} 启动时间早于前一轮")
            previous = start
        parent = item.get("parent")
        if parent is not None:
            _check(isinstance(parent, dict) and _text(parent.get("round")) and
                   _text(parent.get("variant")) and parent["variant"] in seen.get(parent["round"], set()),
                   f"{key} 的父方案须来自先前轮次")
        arms = item.get("arms")
        _check(isinstance(arms, list) and arms, f"{key} 缺少方案")
        seen[key] = set()
        for arm in arms:
            _check(isinstance(arm, dict) and _text(arm.get("id")) and arm["id"] not in seen[key],
                   f"{key} 方案编号为空或重复")
            seen[key].add(arm["id"])
            _check(_text(arm.get("need")), f"{key} / {arm['id']} 缺少改善需求")
            refs = arm.setdefault("hypothesis_ids", [])
            _check(isinstance(refs, list) and all(_text(k) and k in hypotheses for k in refs)
                   and len(refs) == len(set(refs)), f"{key} / {arm['id']} 假设引用无效或重复")
            effect = arm.get("effect", "neutral")
            _check(effect in ("better", "worse", "mixed", "neutral", "pending"), f"{key} 结果类型无效")
            deltas = arm.get("deltas", {})
            _check(isinstance(deltas, dict) and all(type(d) in (int, float) and isfinite(d)
                   for d in deltas.values()), f"{key} 方案差值无效")
            if effect in ("better", "worse", "mixed"):
                _check(_text(arm.get("evidence")), f"{key} / {arm['id']} 缺少判定依据")
    return rounds


def _variants(plan):
    # Reusing a completed reference must not create another experiment node.
    return [v for v, c in plan["variants"].items() if c["source"] == "train"]


def _current(plan, spec):
    """Derive experimental hypotheses, but only use explicitly recorded user goals."""
    hypotheses = plan["hypotheses"]
    refs = {v: set() for v in _variants(plan)}
    for contrast in plan["contrasts"]:
        for v, weight in contrast["weights"].items():
            if weight == 1 and v in refs and v != plan["baseline"]:
                refs[v].update(contrast.get("hypotheses", [contrast.get("hypothesis")]))
    arms = []
    for v, keys in refs.items():
        _check(keys <= hypotheses.keys(), f"{v} 引用了未定义的研究假设")
        ids = [k for k in hypotheses if k in keys]
        need = spec.get("needs", {}).get(v)
        if not need:
            need = ("建立基线" if v == plan["baseline"] else
                    " ".join(hypotheses[k] for k in ids) or plan["objective"])
        arms.append({"id": v, "need": need, "hypothesis_ids": ids})
    return {"round": plan["round"], "need": spec.get("need", plan["objective"]),
            "started_at": spec.get("started_at"), "parent": spec.get("parent"),
            "reason": spec.get("reason", ""), "user_goals": spec.get("user_goals", []),
            "hypotheses": hypotheses, "arms": arms}


def load(plan, plan_path, root=None, previous_tree=None):
    """Only import an explicitly named prior tree, then reuse its local copy."""
    sidecar = Path(plan_path).with_suffix(".tree.local.json")
    if not sidecar.is_file():
        sidecar = Path(plan_path).with_suffix(".tree.json")
    local = Path(root) / "tree.json" if root else None
    saved = _read(local) if local and local.is_file() else {}
    if local and local.is_file():
        rounds = saved.get("rounds")
        _check(saved.get("project") == plan["project"] and isinstance(rounds, list) and rounds and
               isinstance(rounds[-1], dict) and rounds[-1].get("round") == plan["round"],
               "已有快照与本轮不符")
    spec = _read(sidecar) if sidecar.is_file() else saved.get("spec", {})
    _check(isinstance(spec, dict) and (spec or not sidecar.is_file()), "改善需求文件格式错误")
    if spec:
        _check((spec.get("project"), spec.get("round")) == (plan["project"], plan["round"]),
               "计划和改善需求的项目或轮次不符")
        needs = spec.get("needs")
        _check(_text(spec.get("need")) and isinstance(needs, dict) and
               set(needs) == set(_variants(plan)) and all(map(_text, needs.values())),
               "请填写本轮 need，并为每个新训练方案填写 needs")
    directions = spec.get("directions", {})
    allowed = plan["evaluation"]["primary"] + plan["evaluation"].get("checks", [])
    _check(isinstance(directions, dict) and all(k in allowed and v in ("min","max","one")
           for k, v in directions.items()), "指标或优化方向无效")
    history = spec.get("history", saved.get("rounds", [])[:-1])
    goal = spec.get("goal", saved.get("goal"))
    if previous_tree:
        prior = _read(Path(previous_tree))
        _check(prior.get("project") == plan["project"], "禁止跨项目导入历史")
        _check(not spec.get("history"), "不能同时提供 history 和 --previous-tree")
        history = prior.get("rounds")
        _check(history, "上一轮实验树为空")
        goal = goal or prior.get("goal")
    _check(isinstance(history, list), "历史轮次应为列表")
    _check(goal is None or _text(goal), "任务目标应为非空文本")
    _check(not history or spec, "接续实验请先填写本轮改善需求")
    current = _current(plan, spec)
    if current["parent"]:
        _check(isinstance(current["parent"], dict) and current["parent"].get("variant") == plan["baseline"],
               "父方案与本轮基线不一致")
    history = _validated(history + [current])[:-1]
    return {"project": plan["project"], "goal": goal or plan["objective"],
            "spec": {k: v for k, v in spec.items() if k != "history"}, "rounds": history}


def _progress(state):
    """Count jobs with all artifacts separately from a verified round."""
    jobs = state["jobs"]
    total = len(jobs)
    if not total:
        return "暂无训练任务"
    trained, evaluated = state["trained"], state["evaluated"]
    problems = sum(j["stage"] in ("unknown", "failed", "blocked") for j in jobs)
    if state.get("validation_error") or problems:
        phase = f"{problems} 项任务待核实" if problems else "核验异常"
    elif state["complete"]:
        phase = "结果已核验"
    elif evaluated == total:
        if state.get("verified"):
            phase = "待核验统计与配对结果"
        elif state.get("checks", {}).get("evaluation") not in (None, 0):
            phase = "评测退出异常"
        else:
            phase = "等待最终核验"
    elif trained == total:
        phase = "评测中"
    else:
        percent = sum(j["step"] for j in jobs) / sum(j["total"] for j in jobs)
        phase = f"训练进度 {percent:.1%}"
    return f"训练完成 {trained}/{total}　评测齐全 {evaluated}/{total}　{phase}"


def build(plan, state, summary, context=None, *, journal=""):
    context = context or {"project": plan["project"], "goal": plan["objective"], "spec": {}, "rounds": []}
    spec = context["spec"]
    current = _current(plan, spec)
    current["progress_summary"] = _progress(state)
    # Keep the latest dated research entry when this round becomes history.
    entries = re.split(r"(?m)^## [0-9]{4}-[0-9]{2}-[0-9]{2}T[^\n]*$", journal)
    current["progress_note"] = entries[-1].strip()
    starts = [j["started_at"] for j in state["jobs"] if j.get("started_at")]
    current["started_at"] = spec.get("started_at") or (min(starts, key=monitor.timepoint) if starts else None)
    for arm in current["arms"]:
        v = arm["id"]
        outcome = assess(plan, state, summary, v, spec.get("directions", {}))
        config = {k: x for k, x in plan["variants"][v].items() if k != "source"}
        arm.update(baseline=plan["baseline"], config=config, **outcome)
    rounds = _validated([*context["rounds"], current])
    return {**context, "rounds": rounds}
