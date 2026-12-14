"""Fail-closed checks for published metrics from independent evaluation commands."""
import csv
import json
import re
import shutil
import tempfile
from pathlib import Path

from . import analysis, workspace


def _json(path):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError(f"JSON 键重复 {path}")
        return obj

    if not path.is_file() or path.is_symlink():
        raise ValueError(f"缺少常规文件 {path}")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def _present(path):
    if path.is_symlink():
        return False
    if path.is_file():
        return path.stat().st_size > 0
    entries = list(path.rglob("*")) if path.is_dir() else []
    return (not any(child.is_symlink() for child in entries)
            and any(child.is_file() and child.stat().st_size for child in entries))


def validate_outputs(plan, out):
    """Apply the same artifact checks at publication and on later snapshots."""
    if out.is_symlink():
        raise ValueError(f"产物目录不允许为软链接 {out}")
    for name in plan["evaluation"].get("required_outputs", []):
        if not re.fullmatch(r"[\w][\w.-]*", name) or not _present(out / name):
            raise ValueError(f"无效的评测产物 {out} {name}")


def read_metrics(plan, d):
    required = {k for group in ("primary", "checks", "descriptive")
                for k in plan["evaluation"].get(group, [])}
    data = _json(d / "metrics.json")
    if not isinstance(data, dict) or not data or not required.issubset(data):
        raise ValueError(f"缺少约定指标 {d.name}")
    if {"variant", "seed"} & data.keys():
        raise ValueError(f"评测表不能包含种子或方案名 {d.name}")
    for key, value in data.items():
        if not analysis.valid_metric(key, value):
            requirement = "0 到 100 之间的百分数" if key.endswith("_pct") else "有限数值"
            raise ValueError(f"{d.name} 的 {key} 必须为{requirement}")
    return data


def _tasks(plan, root):
    for variant, config in plan["variants"].items():
        if not re.fullmatch(r"[\w][\w.-]*", variant) or config["source"] not in ("train", "reuse"):
            raise ValueError(f"方案无效 {variant}")
        for seed in plan["train_seeds"]:
            if type(seed) is not int or seed < 0:
                raise ValueError("训练种子无效")
            directory = root / "jobs" / f"{variant}-s{seed}"
            if directory.is_symlink() or directory.parent.is_symlink():
                raise ValueError(f"任务目录不允许为软链接 {directory}")
            yield variant, seed, config["source"], directory


def validate_trials(plan, run_dir):
    """Verify full evaluation sample identities per seed, independent of row order."""
    keys = [k for k in plan["evaluation"].get("pair_by", []) if k != "train_seed"]
    if not keys:
        return
    reference = {}
    for _, seed, _, d in _tasks(plan, Path(run_dir)):
        path = d / "trials.csv"
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"缺少配对记录 {path}")
        identities = set()
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, strict=True)
            names = reader.fieldnames or []
            if len(names) != len(set(names)) or not set(keys).issubset(names):
                raise ValueError(f"配对字段缺失或重复 {path}")
            for row in reader:
                if None in row or None in row.values() or row.get("train_seed", str(seed)) != str(seed):
                    raise ValueError(f"记录损坏或种子不匹配 {path}")
                identity = tuple(row[k].strip() for k in keys)
                if not all(identity) or identity in identities:
                    raise ValueError(f"配对样本重复或为空 {path}")
                identities.add(identity)
        expected = plan["evaluation"].get("trials_per_seed")
        if not identities or (expected is not None and len(identities) != expected):
            raise ValueError(f"样本数与计划不符 {path}")
        if reference.setdefault(seed, identities) != identities:
            raise ValueError(f"配对样本不匹配 {path}")


def _expected_digest(plan, root, variant):
    from .experiment import materialize

    with tempfile.TemporaryDirectory() as temp:
        code = Path(temp) / "code"
        shutil.copytree(root / "source", code)
        config = materialize(plan, variant, code)
        return workspace.plan_digest([workspace.fingerprint(code), config])


def _check_execution(job, d, plan, seed, variant, expected_digest):
    required = plan["evaluation"].get("required_outputs", [])
    total = plan["training"]["iterations"]
    if (job.get("variant") != variant or job.get("seed") != seed or job.get("stage") != "completed"
            or job.get("step") != total or job.get("total") != total
            or not set(required).issubset(job.get("outputs", []))):
        detail = f" · {job['error']}" if job.get("error") else ""
        raise ValueError(f"训练或评测未完成 {d.name}{detail}")
    attempt = job.get("attempt")
    if type(attempt) is not int or attempt < 1:
        raise ValueError(f"尝试编号无效 {d.name}")
    out = d / f"attempt-{attempt:03d}" / "out"
    if out.parent.is_symlink():
        raise ValueError(f"产物目录不允许为软链接 {out}")
    receipt = _json(out.parent / "result.json")
    if (not isinstance(receipt, dict) or receipt.get("id") != d.name or receipt.get("attempt") != attempt
            or receipt.get("stage") != "completed" or receipt.get("exit_codes") != {"train": 0, "evaluate": 0}):
        raise ValueError(f"尝试退出状态无效 {d.name}")
    if expected_digest and (receipt.get("input_digest") != expected_digest
                            or receipt.get("plan_digest") != workspace.plan_digest(plan)):
        raise ValueError(f"任务输入与已审查的代码或参数不一致 {d.name}")
    validate_outputs(plan, out)
    tables = ["metrics.json"]
    if any(k != "train_seed" for k in plan["evaluation"].get("pair_by", [])):
        tables.append("trials.csv")
    for table in tables:
        original, published = out / table, d / table
        if (not all(p.is_file() and not p.is_symlink() for p in (original, published))
                or (table == "metrics.json" and _json(original) != _json(published))
                or (table == "trials.csv" and original.read_bytes() != published.read_bytes())):
            raise ValueError(f"发布的表与评测尝试不匹配 {d.name} {table}")


def collect(plan, run_dir):
    """Load one finite row per variant/seed or raise before statistical analysis."""
    root = Path(run_dir)
    if "execution" in plan and not (root / "manifest.json").is_file():
        raise ValueError("缺少实验源码清单")
    if (root / "manifest.json").exists():
        manifest = workspace.verify(root)
        digest = workspace.plan_digest(plan)
        if manifest.get("plan_sha256") != digest:
            raise ValueError("运行计划摘要不匹配")
    if (root / "plan.json").exists() and _json(root / "plan.json") != plan:
        raise ValueError("分析计划与运行计划不匹配")
    tasks = list(_tasks(plan, root))
    expected = {d.name for _, _, source, d in tasks if source == "train"}
    records = _json(root / "jobs.json") if expected or (root / "jobs.json").exists() else []
    if not isinstance(records, list) or any(not isinstance(j, dict) or not isinstance(j.get("id"), str)
                                            for j in records):
        raise ValueError("无效的任务状态")
    jobs = {j["id"]: j for j in records}
    if len(jobs) != len(records) or jobs.keys() != expected:
        raise ValueError("任务重复、缺失或不属于本计划")

    rows, inputs = [], {}
    for variant, seed, source, d in tasks:
        if source == "train":
            if variant not in inputs and "execution" in plan:
                inputs[variant] = _expected_digest(plan, root, variant)
            _check_execution(jobs[d.name], d, plan, seed, variant, inputs.get(variant))
        data = read_metrics(plan, d)
        rows.append(dict(variant=variant, seed=seed, **data))
    try:
        validate_trials(plan, root)
    except csv.Error as exc:
        raise ValueError(f"样本表解析失败 {exc}") from exc
    return rows
