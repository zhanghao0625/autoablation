"""Descriptive directions for an experiment tree, relative to this round's baseline."""
from math import isfinite
from statistics import mean


def _value(metric, x):
    if type(x) not in (float, int) or not isfinite(x):
        raise ValueError(metric)
    if metric.endswith("_pct") and not 0 <= x <= 100:
        raise ValueError(metric)
    return float(x)


def matched_rows(rows, arms, seeds, metrics):
    """Only the two arms on the candidate's own common subset, once per seed."""
    pairs = {}
    for row in rows:
        if row["pair"] != arms[0] or row["seed"] == "pooled":
            continue
        key = row["variant"], row["seed"]
        if type(key[1]) is not int or key in pairs:
            raise ValueError("duplicate or invalid seed")
        for metric in metrics:
            _value(metric, row[metric])
        pairs[key] = row
    if set(pairs) != {(v, s) for v in arms for s in seeds}:
        raise ValueError("missing pair")
    for seed in seeds:
        x, y = (_value("valid", pairs[v, seed]["valid"]) for v in arms)
        if x != y or x <= 0 or x != int(x):
            raise ValueError("inconsistent sample counts")
    return pairs


def _result(effect, evidence, deltas=None):
    return {"effect": effect, "evidence": evidence, "deltas": deltas or {}}


def assess(plan, state, summary, variant, directions):
    """Compare equal-weight paired seed means. Colors do not imply significance."""
    arms = variant, plan["baseline"]
    if variant == plan["baseline"]:
        return _result("neutral", "本轮对照基线")
    if (state.get("complete") is not True or state.get("verified") is not True
            or summary.get("complete") is not True or state.get("validation_error")
            or summary.get("errors")):
        return _result("pending", "等待评测与配对核验")

    ev = plan["evaluation"]
    primary = ev["primary"]
    if not primary or not directions or any(directions.get(k) not in ("min", "max", "one") for k in primary):
        return _result("neutral", "主指标方向未设全")
    checks = [k for k in ev.get("checks", []) if k in directions]
    if any(directions[k] not in ("min", "max", "one") for k in checks):
        return _result("neutral", "约束指标方向无效")

    seeds = plan["train_seeds"]
    deltas, gains = {}, {}
    recovery = None
    try:
        paired = plan.get("adapter") == "partymimic"
        if paired:
            rows = matched_rows(state["continuity"], arms, seeds, primary)
        for key in primary + checks:
            if paired and key in primary:
                data = [[rows[v, s][key] for s in seeds] for v in arms]
            else:
                data = []
                for v in arms:
                    by_seed = summary["groups"][v][key]["by_seed"]
                    if set(by_seed) != {str(s) for s in seeds}:
                        raise ValueError("different seeds")
                    data.append([_value(key, by_seed[str(s)]) for s in seeds])
            # Keep the actual delta for display, including when proximity to 1 is the goal.
            deltas[key] = mean(_value("delta", x - y) for x, y in zip(*data))
            if directions[key] == "one":
                gains[key] = mean(abs(y - 1) - abs(x - 1) for x, y in zip(*data))
            else:
                gains[key] = deltas[key] * (1 if directions[key] == "max" else -1)
            if key == "success_pct":
                recovery = mean(data[0])
    except (KeyError, TypeError, ValueError, OverflowError):
        return _result("pending", "配对样本或种子数据不完整")

    if any(g > 0 for g in gains.values()) and any(g < 0 for g in gains.values()):
        return _result("mixed", "部分指标改善，另有指标退化", deltas)
    if any(gains[k] < 0 for k in primary):
        return _result("worse", "主指标退化，其他指标未改善", deltas)
    if not any(gains[k] > 0 for k in primary):
        return _result("neutral", "主指标持平", deltas)
    target = ev.get("recovery_target_5s_pct")
    if target is not None:
        if recovery is None or type(target) not in (int, float) or not 0 <= target <= 100:
            return _result("neutral", "尚未核验 5 秒恢复率目标", deltas)
        if recovery < target:
            return _result("mixed", f"主指标改善，恢复率 {recovery:.2f}% 未达 {target:g}%", deltas)
    return _result("better", "主指标改善，已比较指标无退化", deltas)
