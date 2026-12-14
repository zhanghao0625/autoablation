"""Research handoff: freeze the two versions, split changes and verify reconstruction."""
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

from . import analysis, design, evaluator, workspace


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _digest(path):
    return workspace.plan_digest(workspace.fingerprint(path))


def protocol(plan):
    """Choices affecting the samples and measurements, independent of their ranking."""
    display = {"primary", "checks", "descriptive", "policy", "labels", "units"}
    return {
        "training": plan["training"], "train_seeds": sorted(plan["train_seeds"]),
        "evaluation": {k: v for k, v in plan["evaluation"].items() if k not in display},
        "commands": {k: plan["execution"][k] for k in ("train", "evaluate")},
        **{k: plan[k] for k in ("data", "dataset") if k in plan},
    }


def measure(path, root, execute):
    """Run the control alone before deciding which metrics and targets to adopt."""
    from . import scheduler

    request = _read(path)
    workspace.check_inputs(path, request)
    plan = {k: request[k] for k in ("project", "baseline", "training", "train_seeds",
                                   "resources", "execution", "evaluation")}
    for key in ("data", "dataset", "example_only", "adapter"):
        if key in request:
            plan[key] = request[key]
    design.check_seeds(request)
    params = request.get("parameters", {})
    if not isinstance(params, dict) or "source" in params or "experiment" in plan["execution"]:
        raise ValueError("基线测量需要原始研究输入和独立的基线参数")
    plan["variants"] = {plan["baseline"]: {"source": "train", **params}}
    seeds = plan["train_seeds"]
    if (not isinstance(seeds, list) or not seeds
            or len(seeds) > plan["resources"].get("max_runs", len(seeds))):
        raise ValueError("请检查基线测量种子数及预算")
    cfg = plan["execution"]
    cfg["source"] = str((path.resolve().parent / cfg["source"]).resolve())
    jobs = scheduler.run_plan(plan, root, execute=execute)
    if not execute:
        return {"dry_run": True, "jobs": [j["id"] for j in jobs]}
    rows = evaluator.collect(plan, root)
    keys = set.intersection(*(set(row) for row in rows)) - {"variant", "seed"}
    metrics = {key: analysis.summarize_seeds({row["seed"]: row[key] for row in rows}) for key in sorted(keys)}
    result = {**protocol(plan), "project": plan["project"], "baseline": plan["baseline"], "parameters": params,
              "source_digest": workspace.plan_digest(workspace.verify(root)["files"]),
              "metrics": metrics}
    workspace.write_json(root / "measurement.json", result)
    return result


def _lines(path):
    data = path.read_bytes() if path.exists() else b""
    if b"\0" in data:
        raise ValueError(f"请从实验源码中排除二进制文件 {path.name}")
    return data.decode("utf-8").splitlines(keepends=True)


_NUMBER = re.compile(r"""^(\s*(?:[\w.]+|["'][^"']+["'])\s*[:=]\s*)
                         ([-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?)
                         (\s*,?\s*(?:\#.*)?)$""", re.VERBOSE)


def _blocks(old, new):
    """Split adjacent numeric assignments without splitting up a function line by line."""
    for op, i, j, a, b in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if op == "replace" and j - i == b - a:
            for x, y in zip(range(i, j), range(a, b)):
                left, right = _NUMBER.match(old[x]), _NUMBER.match(new[y])
                if left and right and left.group(1, 3) == right.group(1, 3) and left[2] != right[2]:
                    if i < x:
                        yield i, x, new[a:y], "ablation"
                    yield x, x + 1, [new[y]], "sensitivity"
                    i, a = x + 1, y + 1
        if i != j or a != b:
            yield i, j, new[a:b], "ablation"


def differences(base, research, params, updates):
    before, after = workspace.fingerprint(base), workspace.fingerprint(research)
    changes = {}
    for path in sorted(before.keys() | after.keys()):
        if before.get(path) == after.get(path):
            continue
        old, new = _lines(base / path), _lines(research / path)
        blocks = list(_blocks(old, new)) or [(0, 0, [], "ablation")]
        for n, (start, end, lines, kind) in enumerate(blocks, 1):
            label = f"{path} · 第 {start + 1} 行"
            if kind == "sensitivity":
                left, right = _NUMBER.match(old[start]), _NUMBER.match(lines[0])
                label = f"{left[1].strip(' =:')} {left[2]} → {right[2]}"
            changes[f"{path}#{n}"] = dict(path=path, start=start, end=end, lines=lines,
                                           delete=path not in after, kind=kind, label=label)
            if kind == "sensitivity":
                changes[f"{path}#{n}"]["before"] = float(left[2])
    for key, value in updates.items():
        if key in params and workspace.plan_digest(params[key]) == workspace.plan_digest(value):
            continue
        numeric = all(type(x) in (int, float) for x in (params.get(key), value))
        label = f"{key} {params[key]} → {value}" if numeric else f"参数 {key}"
        changes["param:" + key] = dict(parameter=key, value=value, label=label,
                                       kind="sensitivity" if numeric else "ablation")
    if not changes:
        raise ValueError("研究代码和参数与基线一致，无需训练")
    return changes


def inputs(parameters, changes, keys):
    params = dict(parameters)
    files = defaultdict(list)
    for key in keys:
        change = changes[key]
        if "parameter" in change:
            params[change["parameter"]] = change["value"]
        else:
            path = Path(change["path"])
            if path.is_absolute() or ".." in path.parts or not path.parts:
                raise ValueError("模块路径须在代码快照内")
            files[path].append(change)
    return params, files


def apply_files(folder, files):
    for relative, patches in files.items():
        path = folder / relative
        if patches[0]["delete"]:
            path.unlink()
            continue
        lines = _lines(path)
        for patch in sorted(patches, key=lambda x: x["start"], reverse=True):
            lines[patch["start"]:patch["end"]] = patch["lines"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes("".join(lines).encode("utf-8"))


def _groups(request, changes):
    groups = request.get("modules")
    if not isinstance(groups, dict) or not groups:
        raise ValueError("请先预览差异并填写 modules，未审核假设时不生成实验")
    used = set()
    for name, group in groups.items():
        if not isinstance(group, dict) or not design._names(group.get("changes")) or not group["changes"]:
            raise ValueError(f"{name} 缺少有效的 changes")
        for key in group["changes"]:
            if key not in changes or key in used:
                raise ValueError(f"{name} 的差异不存在或重复分配 {key}")
            used.add(key)
    if used != changes.keys():
        raise ValueError("存在未分配的差异 " + "、".join(sorted(changes.keys() - used)))
    return groups


def _review_module(name, group, request):
    if "reject_reason" in group:
        if not design._text(group["reject_reason"]):
            raise ValueError(f"{name} 缺少不采纳理由 reject_reason")
        return
    for k in ("hypothesis", "falsifier"):
        if not design._text(group.get(k)):
            raise ValueError(f"{name} 需要说明机制与反证条件，缺少 {k}")
    if group["falsifier"].strip() == group["hypothesis"].strip():
        raise ValueError(f"{name} 反证条件不能与假设相同")
    metric = group.get("metric")
    if metric not in request["evaluation"]["primary"]:
        raise ValueError(f"{name} 的 metric 必须引用主指标")
    direction = request["directions"][metric]
    if group.setdefault("direction", direction) != direction:
        raise ValueError(f"{name} 的预期方向与 {metric} 不一致")
    if not design._names(group.get("dependencies")) or set(group["dependencies"]) - set(group["changes"]):
        raise ValueError(f"{name} 需要声明 dependencies，无依赖用 []，相互依赖的差异需合并")


def successor(root, project):
    from . import confirmation

    record = evaluator._json(root / "baseline.json")
    plan = evaluator._json(root / "plan.json")
    state = evaluator._json(root / "status.json")
    history = evaluator._json(root / "tree.json")
    if (plan["project"] != project
            or workspace.plan_digest(state.get("decision")) != workspace.plan_digest(record["decision"])
            or state.get("verified") is not True or state.get("complete") is not True
            or state.get("validation_error")):
        raise ValueError("上一轮基线与项目或核验结果不一致")
    confirmation.verify_previous(root, plan, record, tree=history)
    return record, history


PAPER2CODE_REPO = "https://github.com/PrathamLearnsToCode/paper2code.git"


def paper_skill():
    """Return the skill entry for Codex. Fetch a fresh default branch only if absent."""
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    installed = [home / "skills/paper2code", Path.home() / ".agents/skills/paper2code"]
    required = ["SKILL.md", "scripts/fetch_paper.py", "scripts/extract_structure.py",
                "pipeline/01_paper_acquisition.md", "pipeline/02_contribution_identification.md",
                "pipeline/03_ambiguity_audit.md", "pipeline/04_code_generation.md",
                "pipeline/05_walkthrough_notebook.md"]

    def complete(path):
        return all((path / name).is_file() for name in required)

    for path in installed:
        if complete(path):
            return path / "SKILL.md"
    # Never overwrite an incomplete local installation.
    cache = home / "cache/autoablation"
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / "paper2code"
    if not complete(path):
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            checkout = Path(tmp) / "checkout"
            subprocess.run(["git", "clone", "--depth=1", PAPER2CODE_REPO, str(checkout)],
                           check=True, timeout=120)
            skill = checkout / "skills/paper2code"
            if not complete(skill):
                raise ValueError("上游 paper2code 缺少必要文件")
            skill.rename(path)
    return path / "SKILL.md"


def _diff(base, modified, params, updates, changes):
    parts = []
    for path in sorted({c["path"] for c in changes.values() if "path" in c}):
        parts.extend(difflib.unified_diff(_lines(base / path), _lines(modified / path),
                                          "baseline/" + path, "modified/" + path))
    if updates:
        def dump(values):
            return (json.dumps(values, ensure_ascii=False, indent=2, sort_keys=True) + "\n").splitlines(True)
        parts.extend(difflib.unified_diff(dump(params), dump({**params, **updates}),
                                          "baseline/parameters.json", "modified/parameters.json"))
    return "".join(s if s.endswith("\n") else s + "\n\\ No newline at end of file\n" for s in parts)


def _check_split(base, modified, params, updates, changes, groups):
    """Check each module in isolation and recompose all edits against the actual target."""
    def check_python(path):
        if path.suffix == ".py" and path.exists():
            try:
                compile(path.read_bytes(), str(path), "exec")
            except SyntaxError as exc:
                raise ValueError(f"{path.name} 模块拆分后语法错误，第 {exc.lineno} 行") from exc

    with tempfile.TemporaryDirectory(dir=base.parent) as tmp:
        root = Path(tmp)
        for group in groups.values():
            _, files = inputs(params, changes, group["changes"])
            with tempfile.TemporaryDirectory(dir=root) as work:
                folder = Path(work)
                for name in files:
                    if (base / name).is_file():
                        (folder / name).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(base / name, folder / name)
                apply_files(folder, files)
                for name in files:
                    check_python(folder / name)
        all_keys = [key for group in groups.values() for key in group["changes"]]
        combined, files = inputs(params, changes, all_keys)
        for name in files:
            if (base / name).is_file():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(base / name, root / name)
        apply_files(root, files)
        for name in files:
            check_python(root / name)
            actual, expected = root / name, modified / name
            if actual.exists() != expected.exists() or actual.exists() and actual.read_bytes() != expected.read_bytes():
                raise ValueError(f"重组后未还原研究版本 {name}")
        if workspace.plan_digest(combined) != workspace.plan_digest({**params, **updates}):
            raise ValueError("重组后未还原研究参数")


def _check_metrics(request, metrics):
    ev, seeds = request["evaluation"], {str(s) for s in request["train_seeds"]}
    required = set(ev["primary"] + ev.get("checks", []) + ev.get("descriptive", []))
    if not isinstance(metrics, dict) or not required.issubset(metrics):
        raise ValueError("基线测量缺少本次研究的指标")
    for metric in required:
        stats = metrics[metric]
        values = stats.get("by_seed") if isinstance(stats, dict) else None
        if (not isinstance(values, dict) or set(values) != seeds
                or any(not analysis.valid_metric(metric, x) for x in values.values())
                or stats != analysis.summarize_seeds(values)):
            raise ValueError(f"基线测量 {metric} 的种子、数值或汇总不一致")


def _prior_pilot(prior):
    """Only an exact, previously reviewed pilot can be superseded automatically."""
    study = prior["execution"].get("experiment", {})
    if "pilot_digest" in study:
        return study["pilot_digest"]
    # Older plans pinned the whole handoff, without a separate pilot digest.
    if not study.get("research_digest"):
        return None
    path = Path(prior["execution"]["source"]).parent / "research.json"
    if path.is_file():
        packet = evaluator._json(path)
        if workspace.plan_digest(packet) == study["research_digest"]:
            pilot = packet["research"].get("measurement")
            if pilot and "source_digest" in pilot:
                return workspace.plan_digest(pilot)


def _record(request, directory, frozen, base, params, previous):
    research = request["research"]
    method = research.get("method", "direct")
    if method not in ("direct", "paper2code"):
        raise ValueError("research.method 应为 direct 或 paper2code")
    record = {"method": method, "diagnosis": research.get("diagnosis", ""),
              "references": research.get("references", []),
              "metrics_confirmed": research.get("metrics_confirmed"),
              "test_note": research.get("test_note", "")}
    if method == "paper2code":
        if not design._text(research.get("paper")) or not design._text(research.get("reproduction_notes")):
            raise ValueError("论文实现需提供 paper 和 paper2code 生成的 reproduction_notes")
        notes = (directory / research["reproduction_notes"]).read_text(encoding="utf-8")
        if not notes.strip():
            raise ValueError("论文复现说明为空")
        record.update(paper=research["paper"], reproduction_notes=notes)
    prior = _read(previous / "plan.json") if previous else None
    measurement = None
    if research.get("measurement"):
        pilot = evaluator._json(directory / research["measurement"])
        if not isinstance(pilot, dict) or pilot.get("project") != request["project"]:
            raise ValueError("基线测量与研究输入不一致")
        record["pilot_digest"] = workspace.plan_digest(pilot)
        if (pilot.get("baseline") == base and pilot.get("source_digest") == _digest(frozen)
                and workspace.plan_digest(pilot.get("parameters")) == workspace.plan_digest(params)):
            measurement = pilot
        elif not prior or record["pilot_digest"] != _prior_pilot(prior):
            raise ValueError("基线测量与研究输入不一致")
    explicit = measurement is not None
    if prior and not explicit:
        measurement = {**protocol(prior), "baseline": base, "round": prior["round"],
                       "metrics": _read(previous / "analysis.json")["groups"][base]}
    if measurement is not None:
        expected = protocol(request)
        mismatch = [k for k in sorted(expected.keys() | {"data", "dataset"})
                    if workspace.plan_digest(measurement.get(k)) != workspace.plan_digest(expected.get(k))]
        if mismatch:
            if explicit or not design._text(record["test_note"]):
                raise ValueError("基线测量条件不一致，请重新测量 · " + "、".join(mismatch))
            record["incomparable"] = mismatch
        else:
            _check_metrics(request, measurement.get("metrics"))
            record["measurement"] = measurement
    if not design._text(record["diagnosis"]):
        raise ValueError("请记录当前代码或现有问题的分析 diagnosis")
    if not record.get("measurement") and not design._text(record["test_note"]):
        raise ValueError("请提供基线测量或用 test_note 说明已有证据、无法测量的原因")
    if record["metrics_confirmed"] is not True:
        raise ValueError("请先与用户确定主指标和约束指标，在研究输入中记录 metrics_confirmed")
    return record


def _handoff_report(packet):
    settings, record = packet["settings"], packet["research"]
    lines = [f"# {settings['project']} · {settings['round']} 研究交付", "",
             settings["objective"], "", f"基线 **{settings['baseline']}**", "",
             "## 指标与基线测量", ""]
    measured = record.get("measurement", {}).get("metrics", {})
    for kind, title in (("primary", "主指标"), ("checks", "约束指标"), ("descriptive", "描述指标")):
        for name in settings["evaluation"].get(kind, []):
            direction = {"min": "降低", "max": "提高", "one": "接近 1"}.get(settings["directions"].get(name), "仅记录")
            value = measured.get(name)
            observation = "未测量"
            if value:
                sd = f" ± {value['sd']:.5g}" if value["sd"] is not None else ""
                observation = f"{value['mean']:.5g}{sd}，{value['n']} 个种子"
            lines.append(f"- {title}　{name}　{direction}　{observation}")
    if record.get("incomparable"):
        lines += ["", "未复用历史测量，条件已变化 · " + "、".join(record["incomparable"])]
    if record["test_note"]:
        lines += ["", record["test_note"]]
    lines += ["", "## 问题与实现", "", record["diagnosis"] or "未补录问题分析", "",
              "直接修改" if record["method"] == "direct" else f"paper2code 复现　{record['paper']}",
              "", "## 模块核对", ""]
    for name, group in packet["modules"].items():
        changes = [packet["changes"][k]["label"] for k in group["changes"]]
        label = design.EXPERIMENT_TYPES[group["type"]]["label"]
        lines.append(f"- **{name} · {label}**　{group.get('need', '')}　{'、'.join(changes)}")
        if "reject_reason" in group:
            lines.append(f"  - 不采纳　{group['reject_reason']}")
        else:
            lines += [f"  - {group['hypothesis']} → {group['metric']} ({group['direction']})",
                      f"  - 反证　{group['falsifier']}"]
    lines += ["", "每处差异均归属一个模块。重组后的代码和参数与研究版本一致。",
              "功能边界和跨文件依赖仍需结合实现核对。", "",
              "[查看代码和参数差异](changes.diff) · [查看模块清单](research.json)"]
    return "\n".join(lines) + "\n"


def prepare(request_path, out=None, previous=None):
    """Preview differences or write a checked research handoff. Never generate training jobs."""
    request = _read(request_path)
    workspace.check_inputs(request_path, request)
    directory = request_path.resolve().parent
    research = request["research"]
    if not isinstance(research, dict) or not isinstance(request.get("execution"), dict):
        raise ValueError("实验输入需要 research 和 execution")
    if "experiment" in request["execution"]:
        raise ValueError("研究输入不能包含生成的模块执行计划")
    if previous:
        prior, history = successor(previous, request["project"])
        base, params = prior["variant"], prior["parameters"]
        source = previous / "baseline"
    else:
        base, params = request["baseline"], request.get("parameters", {})
        source = directory / request["execution"]["source"]
    updates = research.get("parameters", {})
    if not all(isinstance(p, dict) and "source" not in p for p in (params, updates)):
        raise ValueError("parameters 应为参数对象，source 为保留字段")
    source = source.resolve(strict=True)
    modified = (directory / research["source"]).resolve(strict=True) if "source" in research else source
    if not source.is_dir() or not modified.is_dir():
        raise ValueError("基线和研究源码均须为目录")
    if out:
        out = out.resolve()
        if out.is_relative_to(source) or out.is_relative_to(modified):
            raise ValueError("研究交付目录不能放在输入源码内")
        if out.exists():
            raise ValueError("研究目录已存在，请使用新目录")
        out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent if out else None) as tmp:
        root = Path(tmp)
        frozen = root / "source"
        if previous:
            shutil.copytree(source, frozen, symlinks=True)
            if _digest(frozen) != prior["source_digest"]:
                raise ValueError("上一轮基线源码已变化")
        else:
            workspace.copy_source(source, frozen, root)
        other = frozen
        if modified != source:
            other = root / "modified"
            workspace.copy_source(modified, other, root)
        changes = differences(frozen, other, params, updates)
        if not out:
            return {k: {"type": v["kind"], "change": v["label"]} for k, v in changes.items()}
        record = _record(request, directory, frozen, base, params, previous)
        ev = request["evaluation"]
        metrics = ev.get("primary", []) + ev.get("checks", [])
        directions = request.get("directions", {})
        if (not ev.get("primary") or not isinstance(directions, dict) or set(metrics) != set(directions)
                or any(v not in ("min", "max", "one") for v in directions.values())):
            raise ValueError("研究阶段需明确主指标和约束指标方向")
        groups = _groups(request, changes)
        if not design._text(base) or base in groups or "source" in groups:
            raise ValueError("基线编号无效或模块与基线、source 重名")
        for name, group in groups.items():
            kinds = {changes[k]["kind"] for k in group["changes"]}
            group.setdefault("type", "ablation" if "ablation" in kinds else "sensitivity")
            if not isinstance(group["type"], str) or group["type"] not in design.EXPERIMENT_TYPES:
                raise ValueError(f"{name} 模块类型无效")
        _check_split(frozen, other, params, updates, changes, groups)
        for name, group in groups.items():
            _review_module(name, group, request)
        from . import lineage

        evidence = research.get("evidence_from", [])
        lineage.check_evidence(evidence, history["rounds"] if previous else [])
        context = {"evidence_from": evidence, "repeat_reason": research.get("repeat_reason", "")}
        if previous:
            if any(r["round"] == request["round"] for r in history["rounds"]):
                raise ValueError("接续时请提供新的轮次编号")
            context.update(history=history["rounds"], goal=history["goal"],
                           parent={"round": prior["origin_round"], "variant": base})
        settings = {k: v for k, v in request.items() if k not in ("modules", "research", "parameters")}
        settings["baseline"] = base
        settings["execution"]["source"] = "source"
        packet = dict(settings=settings, research=record, modules=groups, context=context,
                      parameters=params, modified_parameters={**params, **updates},
                      changes=changes, source_digest=_digest(frozen), modified=other.name,
                      modified_digest=_digest(other))
        diff = _diff(frozen, other, params, updates, changes)
        workspace.write_text(root / "changes.diff", diff)
        workspace.write_json(root / "research.json", packet)
        workspace.write_text(root / "research.md", _handoff_report(packet))
        receipt = {"verified": True, "modules": list(groups), "change_count": len(changes),
                   "approved": [k for k, g in groups.items() if "reject_reason" not in g],
                   "rejected": {k: g["reject_reason"] for k, g in groups.items() if "reject_reason" in g},
                   "research_digest": workspace.plan_digest(packet), "diff_digest": workspace.plan_digest(diff)}
        workspace.write_json(root / "review.json", receipt)
        root.rename(out)
        return receipt


def checked(path):
    """The experiment may only consume the exact handoff that passed research checks."""
    packet = _read(path)
    root = path.parent
    receipt = _read(root / "review.json")
    diff = (root / "changes.diff").read_bytes().decode("utf-8")
    if (receipt.get("verified") is not True or receipt["research_digest"] != workspace.plan_digest(packet)
            or receipt["diff_digest"] != workspace.plan_digest(diff)
            or packet["modified"] not in ("source", "modified")
            or _digest(root / "source") != packet["source_digest"]
            or _digest(root / packet["modified"]) != packet["modified_digest"]):
        raise ValueError("研究交付物在核对后发生变化，请重新拆分和核对")
    return packet
