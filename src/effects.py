"""Evidence for paired, equal-weight seed comparisons. No task-specific metrics."""
from math import isfinite, sqrt
from statistics import mean, stdev


def validate_policy(ev):
    rules = ev.get("policy", {})
    names = set(ev["primary"] + ev.get("checks", []))
    if not isinstance(rules, dict) or rules.keys() - names:
        raise ValueError("policy 只能约束已声明的主指标和约束指标")
    for key, rule in rules.items():
        if not isinstance(rule, dict) or rule.keys() - {"min_gain", "tolerance", "floor", "ceiling"}:
            raise ValueError(f"{key} 的 policy 字段无效")
        if any(type(v) not in (int, float) or not isfinite(v) for v in rule.values()):
            raise ValueError(f"{key} 必须使用有限数值")
        if min(rule.get("min_gain", 0), rule.get("tolerance", 0)) < 0:
            raise ValueError(f"{key} 改善门槛和退化容差须非负")
        if "floor" in rule and "ceiling" in rule and rule["floor"] > rule["ceiling"]:
            raise ValueError(f"{key} 的下限高于上限")
        if "min_gain" in rule and key not in ev["primary"]:
            raise ValueError("min_gain 仅适用于主指标")


def _result(effect, evidence, deltas=None, stats=None):
    return {"effect": effect, "evidence": evidence, "deltas": deltas or {}, "paired_stats": stats or {}}


def assess(plan, state, summary, variant, directions, *, target=None):
    """Use paired gains for ranking evidence, retaining raw deltas for display."""
    base = plan["baseline"]
    if variant == base:
        return _result("neutral", "本轮对照基线")
    if (state.get("complete") is not True or state.get("verified") is not True
            or summary.get("complete") is not True or state.get("validation_error")
            or summary.get("errors")):
        return _result("pending", "等待评测与配对核验")
    ev = plan["evaluation"]
    primary = ev["primary"]
    keys = primary + ev.get("checks", [])
    if not primary or any(directions.get(k) not in ("min", "max", "one") for k in keys):
        return _result("neutral", "指标方向未设全")
    seeds = [str(s) for s in plan["train_seeds"]]
    deltas, stats, improved, failures = {}, {}, [], []
    try:
        for key in keys:
            rule = ev.get("policy", {}).get(key, {})
            data = []
            for arm in (variant, base):
                table = summary["groups"][arm][key]["by_seed"]
                if set(table) != set(seeds) or any(type(x) not in (int, float) or not isfinite(x)
                                                     for x in table.values()):
                    raise ValueError("invalid seed data")
                data.append([table[s] for s in seeds])
            pairs = list(zip(*data))
            deltas[key] = mean(a-b for a,b in pairs)
            direction = directions[key]
            gains = [abs(b-1)-abs(a-1) if direction == "one" else
                     a-b if direction == "max" else b-a for a,b in pairs]
            if not all(map(isfinite, gains)) or not isfinite(deltas[key]):
                raise ValueError("invalid paired differences")
            gain = mean(gains)
            se = stdev(gains) / sqrt(len(seeds)) if len(seeds) > 1 else None
            # One standard error is a screening heuristic, not a significance test.
            threshold = max(rule.get("min_gain", 0), se or 0)
            wins = sum(g > 0 for g in gains)
            stats[key] = dict(gain=gain, se=se, wins=wins, n=len(seeds), threshold=threshold)
            value = mean(data[0])
            if value < rule.get("floor", value) or value > rule.get("ceiling", value):
                failures.append(f"{key} 超出约定范围")
            elif gain < -rule.get("tolerance", 0):
                failures.append(f"{key} 退化超出容差")
            if key in primary and gain > 1e-9 and gain >= threshold and 2*wins > len(seeds):
                improved.append(key)
    except (KeyError, TypeError, ValueError, OverflowError):
        return _result("pending", "配对样本或种子数据不完整")
    if failures:
        return _result("mixed" if improved else "worse", "，".join(failures), deltas, stats)
    target = target or plan.get("execution", {}).get("experiment", {}).get("targets", {}).get(variant)
    if target and target not in improved:
        return _result("neutral", f"预先指定的 {target} 未达到改善门槛", deltas, stats)
    if not improved:
        return _result("neutral", "主指标未达到改善幅度或多数种子未改善", deltas, stats)
    return _result("better", "、".join(improved) + " 达到改善门槛，约束通过", deltas, stats)
