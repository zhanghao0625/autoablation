"""Paired training-seed statistics after sample identity checks by the evaluator."""

from html import escape
from math import fsum, isfinite
from statistics import mean, stdev

from .design import EXPERIMENT_TYPES, review


def summarize_seeds(values):
    xs = list(values.values())
    return {
        "n": len(xs),
        "mean": mean(xs),
        "sd": stdev(xs) if len(xs) > 1 else None,
        "by_seed": {str(s): x for s, x in values.items()},
    }


def valid_metric(name, value):
    """Apply the same domain checks to measurements, pilots and both evaluation stages."""
    try:
        return (type(value) in (int, float) and isfinite(value)
                and (not name.endswith("_pct") or 0 <= value <= 100))
    except OverflowError:
        return False


def _label(weights):
    return " + ".join(k for k, w in weights.items() if w > 0) + "".join(
        " − " + k for k, w in weights.items() if w < 0
    )


def analyze(plan, rows):
    """Require one finite, complete row per variant and seed, including reuse.

    Rows may be read from CSV. Do not pool across seeds or drop a failed arm.
    """
    check = review(plan)
    errors = check["errors"]
    result = {
        "complete": False, "errors": errors, "warnings": check["warnings"],
        "metrics": [], "expected": 0, "observed": 0, "groups": {}, "contrasts": [],
    }
    if not check["ok"]:
        return result
    result["experiment_types"] = dict(plan.get("experiment_types", {}))
    seeds = plan["train_seeds"]
    expected = {(v, s) for v in plan["variants"] for s in seeds}
    result["expected"] = len(expected)
    ev = plan["evaluation"]
    metrics = [m for cat in ("primary", "checks", "descriptive") for m in ev.get(cat, [])]
    result["metrics"] = metrics
    data = {}
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            errors.append(f"第 {i} 行不是指标记录")
            continue
        variant, seed = row.get("variant"), row.get("seed")
        if isinstance(seed, str) and seed.isdecimal():
            seed = int(seed)
        key = (variant, seed)
        if type(seed) is not int or not isinstance(variant, str) or key not in expected:
            errors.append(f"第 {i} 行方案或种子不在计划内")
            continue
        if key in data:
            errors.append(f"{variant}-s{seed} 重复，需先确认有效尝试")
            continue
        data[key] = {}
        for metric in metrics:
            try:
                x = row.get(metric)
                if isinstance(x, str):  # CSV rows
                    x = float(x)
                if not valid_metric(metric, x):
                    raise ValueError("invalid metric")
                data[key][metric] = float(x)
            except (ValueError, OverflowError):
                errors.append(f"{variant}-s{seed} 缺少有效指标 {metric}")
    for v, s in sorted(expected - data.keys()):
        errors.append(f"缺少 {v}-s{s}")
    result["observed"] = sum(len(row) == len(metrics) for row in data.values())
    if errors:
        return result

    for variant in plan["variants"]:
        result["groups"][variant] = {
            m: summarize_seeds({s: data[variant, s][m] for s in seeds}) for m in metrics
        }
    for contrast in plan["contrasts"]:
        weights = contrast["weights"]
        # Difference first, summarize second. This preserves within-seed covariance.
        summary = {}
        for m in metrics:
            summary[m] = summarize_seeds({
                s: fsum(w * data[v, s][m] for v, w in weights.items()) for s in seeds
            })
        result["contrasts"].append({
            "kind": contrast["kind"], "weights": weights, "label": _label(weights),
            "hypotheses": contrast.get("hypotheses", [contrast.get("hypothesis")]),
            "metrics": summary,
        })
    result["complete"] = True
    return result


def _cell(x):
    return " ".join(escape(str(x)).replace("|", "&#124;").splitlines())


def _value(x):
    return f"{x:.5g}" if x is not None else "—"


def render_report(plan, analysis_result):
    """Produce a Markdown report without declaring a winner from partial results."""
    r = analysis_result
    title = f"{_cell(plan.get('project', ''))} · {_cell(plan.get('round', ''))}"
    lines = [f"# {title}", "", _cell(plan.get("objective", "")), "",
             f"完整记录 {r['observed']}/{r['expected']}，含复用基线。"]
    types = r.get("experiment_types", {})
    if types:
        lines += ["", "## 实验类型", ""]
        for kind, info in EXPERIMENT_TYPES.items():
            ids = [_cell(v) for v, value in types.items() if value == kind]
            if ids:
                lines.append(f"- **{info['label']} {kind.title()}**　{'、'.join(ids)}")
        lines.append("")
    lines.extend(f"- {_cell(w)}" for w in r["warnings"])
    if not r["complete"]:
        lines += ["", "**暂缓比较**。先核对以下问题，再作判断。", ""]
        lines.extend(f"- {_cell(e)}" for e in r["errors"])
        return "\n".join(lines) + "\n"

    seeds = plan["train_seeds"]
    lines += ["", f"基线 {_cell(plan['baseline'])}。各组按 {len(seeds)} 个训练种子等权汇总。"
              "差值和交互项先在同一种子内计算，再取均值与样本标准差。"
              "百分比的差值用百分点表示。", "", "## 研究假设", ""]
    lines.extend(f"- **{_cell(k)}**　{_cell(v)}" for k, v in plan["hypotheses"].items())
    header = "| 方案或对照 | " + " | ".join(f"种子 {s}" for s in seeds) + " | 均值 | 样本标准差 |"
    for category, heading in (("primary", "主指标"), ("checks", "约束指标"), ("descriptive", "描述指标")):
        for metric in plan["evaluation"].get(category, []):
            lines += ["", f"## {heading} · {_cell(metric)}", "", header,
                      "|---|" + "---:|" * (len(seeds) + 2)]
            items = [(v, row[metric]) for v, row in r["groups"].items()]
            items += [(f"{c['label']} ({', '.join(c['hypotheses'])})", c["metrics"][metric])
                      for c in r["contrasts"]]
            for name, stat in items:
                values = [stat["by_seed"][str(s)] for s in seeds] + [stat["mean"], stat["sd"]]
                lines.append(f"| {_cell(name)} | " + " | ".join(map(_value, values)) + " |")
    return "\n".join(lines) + "\n"
