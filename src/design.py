"""Plan review and factorial designs. These functions never launch jobs."""

import math
import re
from copy import deepcopy
from itertools import product


EXPERIMENT_TYPES = {
    "ablation": {"label": "消融实验", "purpose": "验证某个模块是否有效"},
    "sensitivity": {"label": "参数实验", "purpose": "确定合理的参数范围"},
}


def experiment_types(plan, spec=None):
    """Resolve candidate intent separately from training factors and contrasts."""
    spec = spec or {}
    if "experiment_types" not in plan and "experiment_types" not in spec:
        return {}  # Older plans did not record intent.
    types = plan.get("experiment_types", spec.get("experiment_types"))
    if "experiment_types" in spec and spec["experiment_types"] != types:
        raise ValueError("计划与实验树的 experiment_types 不一致")
    if not isinstance(types, dict):
        raise ValueError("experiment_types 应为方案编号到实验类型的映射")
    candidates = [v for v, c in plan["variants"].items()
                  if v != plan["baseline"] and c["source"] == "train"]
    missing = [v for v in candidates if v not in types]
    extra = [v for v in types if v not in candidates]
    if missing or extra:
        raise ValueError("experiment_types 只标注新训练的候选方案" +
                         (f"，缺少 {', '.join(missing)}" if missing else "") +
                         (f"，多余 {', '.join(extra)}" if extra else ""))
    for v, kind in types.items():
        if not isinstance(kind, str) or kind not in EXPERIMENT_TYPES:
            raise ValueError(f"{v} 的实验类型须为 " + "、".join(EXPERIMENT_TYPES) + " 之一")
    return {v: types[v] for v in candidates}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _names(values):
    return isinstance(values, list) and all(map(_text, values)) and len(values) == len(set(values))


def _parameters(config):
    return {k: v for k, v in config.items() if k != "source"}


def _check_modules(plan, params):
    """Keep the reviewed contrasts consistent with the code actually dispatched."""
    execution = plan.get("execution")
    if not isinstance(execution, dict) or "experiment" not in execution:
        return
    study = execution["experiment"]
    required = ("modules", "changes", "parameters", "directions")
    if (not isinstance(study, dict) or not _text(study.get("source_digest"))
            or not all(isinstance(study.get(k), dict) for k in required)):
        raise ValueError("模块实验缺少拆分记录")
    from . import experiment
    if study.get("digest") != experiment.digest(plan):
        raise ValueError("计划与研究交付不一致，请重新生成候选")
    base = plan["baseline"]
    names = params.keys() - {base}
    if (not names or study["modules"].keys() != names or plan.get("experiment_types", {}).keys() != names
            or any(item["source"] != "train" for item in plan["variants"].values())):
        raise ValueError("拆分模块与候选方案不一致")
    assigned = []
    for name, cfg in params.items():
        if cfg.keys() != names or any(type(v) is not bool or v != (k == name) for k, v in cfg.items()):
            raise ValueError(f"{name} 只允许启用对应的单个模块")
        if name != base:
            keys = study["modules"][name]
            if not keys or not _names(keys):
                raise ValueError(f"{name} 没有有效的改动")
            assigned.extend(keys)
    if len(assigned) != len(study["changes"]) or set(assigned) != study["changes"].keys():
        raise ValueError("每处研究改动必须恰好分配给一个模块")
    ev = plan["evaluation"]
    if set(study["directions"]) != set(ev["primary"] + ev.get("checks", [])) or any(
            v not in ("min", "max", "one") for v in study["directions"].values()):
        raise ValueError("请在 directions 指定所有主指标及约束指标方向")
    if len(plan["contrasts"]) != len(names) or not all(
            any(c["weights"] == {name: 1, base: -1} for c in plan["contrasts"]) for name in names):
        raise ValueError("每个模块都应与同一基线进行一次配对比较")


def _check_contrast(spec, variants, hypotheses):
    """Return a rejection reason, or None if the contrast is identifiable."""
    if not isinstance(spec, dict):
        return "对照应为对象"
    refs = spec.get("hypotheses", [spec.get("hypothesis")])
    if not refs or not _names(refs) or set(refs) - hypotheses.keys():
        return "请引用已定义的研究假设"
    weights = spec.get("weights")
    if not isinstance(weights, dict) or not weights or weights.keys() - variants.keys():
        return "权重为空或引用了未知方案"
    if any(type(w) not in (int, float) or w not in (-1, 1) for w in weights.values()) or sum(weights.values()):
        return "差值权重应为 +1 和 -1，且总和为零"

    configs = [variants[key] for key in weights]
    first = configs[0]
    factors = {k for k in first if any(other[k] != first[k] for other in configs[1:])}
    if spec.get("kind") == "interaction":
        if len(weights) != 4 or len(factors) != 2:
            return "二阶交互需要两个因素和四个不同组合"
        # With distinct cells, both levels cancelling on each axis implies
        # a complete 2 × 2 rectangle with opposite signs on adjacent corners.
        for key in factors:
            same = [weights[v] for v in weights if variants[v][key] == first[key]]
            other = [c[key] for c in configs if c[key] != first[key]]
            if len(same) != 2 or sum(same) or other[0] != other[1]:
                return "交互项须覆盖 2 × 2 全部组合，每个因素的同一水平权重相消"
    elif spec.get("kind") in ("add_one", "remove_one", "replacement", "sensitivity"):
        if len(weights) != 2 or len(factors) != 1:
            return "单变量对照应只比较两个方案且只改变一个因素"
    else:
        return "未知对照类型"


def check_training(plan):
    """Validate the inputs shared by baseline measurement, screening and formal runs."""
    seeds = plan.get("train_seeds")
    if not isinstance(seeds, list) or not seeds or any(type(s) is not int or s < 0 for s in seeds):
        raise ValueError("train_seeds 必须是非负整数列表")
    if len(set(seeds)) != len(seeds):
        raise ValueError("train_seeds 不能重复")

    confirmation = plan.get("confirmation_seeds", [])
    if (not isinstance(confirmation, list) or any(type(s) is not int or s < 0 for s in confirmation)
            or len(confirmation) != len(set(confirmation)) or
            set(seeds).intersection(confirmation)):
        raise ValueError("confirmation_seeds 需为与训练种子不相交且不重复的非负整数列表")
    training = plan.get("training")
    if not isinstance(training, dict) or type(training.get("iterations")) is not int or training["iterations"] < 1:
        raise ValueError("training.iterations 应为正整数")
    resources = plan.get("resources", {})
    width = resources.get("gpus_per_run", 0) if isinstance(resources, dict) else None
    if type(width) is not int or width < 0:
        raise ValueError("resources.gpus_per_run 应为非负整数")


def review(plan):
    """Check a JSON plan without modifying it. Report issues before submission."""
    errors, warnings = [], []
    if not isinstance(plan, dict):
        return {"ok": False, "errors": ["计划应为 JSON 对象"], "warnings": []}
    if type(plan.get("schema_version", 1)) is not int or plan.get("schema_version", 1) != 1:
        errors.append("不支持的 schema_version")
    for key in ("project", "round", "objective"):
        if not _text(plan.get(key)):
            errors.append(f"缺少 {key}")
    hypotheses = plan.get("hypotheses")
    if not isinstance(hypotheses, dict) or not hypotheses or not all(
        _text(k) and _text(v) for k, v in hypotheses.items()
    ):
        errors.append("hypotheses 应包含非空假设编号和文本")
        hypotheses = {}
    elif any("运行前需明确预期方向与反证条件" in text for text in hypotheses.values()):
        warnings.append("自动生成的假设需在执行前确认预期方向和反证条件")

    try:
        check_training(plan)
        if len(plan["train_seeds"]) == 1:
            warnings.append("只有一个训练种子，无法估计样本标准差")
    except ValueError as exc:
        errors.append(str(exc))

    evaluation = plan.get("evaluation")
    if not isinstance(evaluation, dict) or not evaluation.get("primary"):
        errors.append("至少指定一个 evaluation.primary 指标")
    else:
        names = [evaluation.get(k, []) for k in ("primary", "checks", "descriptive")]
        if not all(map(_names, names)):
            errors.append("评价指标须为非空字符串列表")
        elif not _names([metric for group in names for metric in group]):
            errors.append("评价指标须为非空字符串，且不可重复")
        elif any({"seed", "variant"}.intersection(group) for group in names):
            errors.append("指标不能使用字段名 seed 或 variant")
        pair_by = evaluation.get("pair_by", ["train_seed"])
        if not _names(pair_by) or "train_seed" not in pair_by:
            errors.append("配对必须包含 train_seed")
        if not _names(evaluation.get("required_outputs", [])):
            errors.append("evaluation.required_outputs 须为不重复的产物名称列表")
        if "trials_per_seed" in evaluation:
            count = evaluation["trials_per_seed"]
            if type(count) is not int or count < 1 or not _names(pair_by) or len(pair_by) < 2:
                errors.append("trials_per_seed 需为正整数并指定逐样本配对字段")

    variants = plan.get("variants")
    if not isinstance(variants, dict) or not _text(plan.get("baseline")) or plan["baseline"] not in variants:
        errors.append("baseline 必须引用 variants 中的方案")
        return {"ok": False, "errors": errors, "warnings": warnings}

    params = {}
    reserved = {"training", "train_seeds", "seed", "iterations", "evaluation", "confirmation_seeds"}
    for name, config in variants.items():
        if not _text(name) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
            errors.append(f"方案编号无效 {name!r}")
        if not isinstance(config, dict) or config.get("source") not in ("train", "reuse"):
            errors.append(f"{name} 的 source 必须指定 train 或 reuse")
            continue
        factors = _parameters(config)
        if factors.keys() & {"experiment_type", "experiment_types"}:
            errors.append(f"{name} 的实验类型应填入顶层 experiment_types，不能作为训练因素")
        if factors.keys() & reserved:
            errors.append(f"{name} 不得覆盖共享训练预算、种子或评测设置")
        if params and factors.keys() != next(iter(params.values())).keys():
            errors.append(f"{name} 的因素字段与其他方案不一致")
        if factors in params.values():
            errors.append(f"{name} 与已有方案的因素完全相同")
        params[name] = factors

    if not errors:
        for name in ("labels", "units"):
            labels = evaluation.get(name, {})
            if not isinstance(labels, dict) or any(not isinstance(value, str) for value in labels.values()):
                errors.append(f"evaluation.{name} 应为指标到文本的映射")
        try:
            experiment_types(plan)
        except ValueError as exc:
            errors.append(str(exc))
    if not errors:
        from . import effects, search
        try:
            effects.validate_policy(evaluation)
            if not isinstance(plan.get("execution", {}), dict):
                raise ValueError("execution 应为对象")
            _check_modules(plan, params)
            budget = search.budget(plan)
        except ValueError as exc:
            errors.append(str(exc))
    contrasts = plan.get("contrasts")
    if not isinstance(contrasts, list) or not contrasts:
        errors.append("至少定义一个 contrasts 对照")
    elif not errors:
        used = set()
        for i, spec in enumerate(contrasts, 1):
            reason = _check_contrast(spec, params, hypotheses)
            if reason:
                errors.append(f"对照 {i} · {reason}")
            else:
                used.update(spec["weights"])
        if not errors and used != variants.keys():
            warnings.append("以下方案未参与对照 " + ", ".join(sorted(variants.keys() - used)))
    result = {"ok": not errors, "errors": errors, "warnings": warnings}
    if not errors:
        result["budget"] = budget
    return result


def generate(plan, factors, *, experiment_type=None):
    """Cross baseline plus alternate levels and create paired and 2-way contrasts.

    Compare each level to baseline within each background, plus pairwise
    interactions at the baseline of remaining factors. The input is preserved.
    """
    if isinstance(plan, dict) and isinstance(plan.get("execution"), dict) and "experiment" in plan["execution"]:
        raise ValueError("模块计划请从研究输入重新拆分并核对，避免候选与源码错配")
    result = deepcopy(plan)
    try:
        base = result["baseline"]
        config = result["variants"][base]
    except (KeyError, TypeError) as exc:
        raise ValueError("缺少基线配置") from exc
    if not isinstance(config, dict) or config.get("source") not in ("train", "reuse"):
        raise ValueError("基线须指定 source 为 train 或 reuse")
    if not isinstance(result.get("train_seeds"), list) or not isinstance(result.get("resources", {}), dict):
        raise ValueError("检查训练种子和资源设置")
    if not all(isinstance(result.get(k, {}), dict) for k in ("hypotheses", "factor_hypotheses")):
        raise ValueError("假设及其映射应为对象")
    if not isinstance(factors, dict) or not factors:
        raise ValueError("至少提供一个因素")
    names = list(factors)
    levels, refs = [], []
    hypotheses = result.setdefault("hypotheses", {})
    for key, choices in factors.items():
        if key not in _parameters(config) or not isinstance(choices, list):
            raise ValueError(f"因素 {key} 需要已知的基线值和候选水平列表")
        values = [config[key]]
        for value in choices:
            if value not in values:
                values.append(deepcopy(value))
        if len(values) == 1:
            raise ValueError(f"因素 {key} 无其他水平")
        levels.append(values)
        ref = result.get("factor_hypotheses", {}).get(key, key)
        if not _text(ref):
            raise ValueError(f"因素 {key} 假设映射无效")
        if ref not in hypotheses:
            if key in result.get("factor_hypotheses", {}):
                raise ValueError(f"因素 {key} 引用了未知假设 {ref}")
            hypotheses[ref] = f"改变 {key} 会影响主指标。运行前需明确预期方向与反证条件。"
        refs.append(ref)

    count = math.prod(map(len, levels))
    requested = (count - int(config["source"] == "reuse")) * len(result["train_seeds"])
    limit = result.get("resources", {}).get("max_runs")
    if limit is not None and (type(limit) is not int or requested > limit):
        raise ValueError(f"设计需要 {requested} 个训练任务，超过 max_runs={limit}")
    result["variants"] = {base: config}
    result["experiment_types"] = {}
    result["contrasts"] = []
    keys = {}
    for i, cell in enumerate(product(*(range(len(values)) for values in levels))):
        if not i:
            keys[cell] = base
            continue
        name = f"v{i:03}"
        if name == base:
            name += "_new"
        keys[cell] = name
        changes = {k: vals[n] for k, vals, n in zip(names, levels, cell)}
        result["variants"][name] = deepcopy({**config, **changes, "source": "train"})
        active = [axis for axis, level in enumerate(cell) if level]
        # A switch is a module change even though bool is a subclass of int.
        kind = experiment_type
        if kind is None:
            numeric = all(type(levels[axis][n]) in (int, float)
                          for axis in active for n in (0, cell[axis]))
            kind = "sensitivity" if numeric else "ablation"
        result["experiment_types"][name] = kind
        for axis in active:
            other = list(cell)
            other[axis] = 0
            result["contrasts"].append({
                "kind": "sensitivity", "hypothesis": refs[axis],
                "weights": {name: 1, keys[tuple(other)]: -1},
            })
        if len(active) == 2:
            a, b = active
            main_a, main_b = list(cell), list(cell)
            main_a[b] = main_b[a] = 0
            result["contrasts"].append({
                "kind": "interaction", "hypotheses": list(dict.fromkeys([refs[a], refs[b]])),
                "weights": {name: 1, keys[tuple(main_a)]: -1, keys[tuple(main_b)]: -1, base: 1},
            })
    validation = review(result)
    if not validation["ok"]:
        raise ValueError(" / ".join(validation["errors"]))
    return result
