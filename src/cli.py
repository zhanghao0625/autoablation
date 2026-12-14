"""Run once, snapshot once, or resume a finite queue. No background polling."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import (
    design,
    evaluator,
    experiment,
    lineage,
    monitor,
    publish,
    research,
    scheduler,
    search,
    workspace,
)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def arguments(argv):
    parser = argparse.ArgumentParser(description="AutoAblation · 实验计划、执行和快照")
    modes = parser.add_subparsers(dest="action", required=True)
    init = modes.add_parser("init", help="创建 Git 忽略的独立目标工作区")
    init.add_argument("name")
    init.add_argument("--goal", required=True)
    history = modes.add_parser("history", help="查询本目标历轮实验及证据")
    history.add_argument("plan", type=Path, help="tree.json")
    history.add_argument("query", nargs="?", default="")
    modes.add_parser("paper2code", help="定位论文复现技能，本地缺失时从 GitHub 获取")
    for cmd, title in (("measure", "单独测量当前基线"), ("screen", "按预算短跑并筛选参数")):
        task = modes.add_parser(cmd, help=title)
        task.add_argument("plan", type=Path, help="request.json" if cmd == "measure" else "research.json")
        task.add_argument("--out", type=Path, required=True)
        task.add_argument("--execute", action="store_true", help="实际执行已授权的计划")
    research_cmd = modes.add_parser("research", help="拆分并审查研究改动")
    research_cmd.add_argument("plan", type=Path, help="request.json")
    research_cmd.add_argument("--from-round", type=Path, help="继承已核验的基线和实验树")
    research_cmd.add_argument("--out", type=Path, help="省略时只预览差异")
    candidates = modes.add_parser("candidates", help="从已核对的研究交付物生成候选实验")
    candidates.add_argument("--screen", type=Path, help="已经完成的参数筛选目录")
    candidates.add_argument("plan", type=Path, help="研究阶段输出的 research.json")
    candidates.add_argument("--out", type=Path, required=True)
    for cmd, desc in [("review","审查实验设计"), ("design","按因素生成实验矩阵"),
                      ("run","预览任务，显式 --execute 后执行或接续"), ("snapshot","只读采集和生成报告")]:
        p = modes.add_parser(cmd, help=desc)
        p.add_argument("plan", type=Path)
        if cmd != "design":
            p.add_argument("--previous-tree", type=Path, help="上一轮导出的 tree.json，首次接续时指定")
        if cmd == "design":
            p.add_argument("--factors",required=True, type=json.loads)
            p.add_argument("--experiment-type", choices=tuple(design.EXPERIMENT_TYPES),
                           help="统一指定新方案类型，默认数值调参为参数实验，模块开关等为消融实验")
            p.add_argument("--out", required=True, type=Path)
        if cmd in ("run","snapshot"):
            p.add_argument("--out", type=Path, required=True)
            p.add_argument("--next-check", help="已在对话中核验的下次唤醒时间，ISO 8601 含时区")
            p.add_argument("--note", help="在本轮研究进度中追加一条记录")
        if cmd == "run":
            p.add_argument("--execute",action="store_true",help="仅用于受信任的本地计划，允许执行命令")
        if cmd == "snapshot":
            p.add_argument("--from-json", type=Path, help="只读导入一次外部采集或重放")
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    try:
        if args.action == "init":
            print(workspace.new_goal(args.name, args.goal))
            return 0
        if args.action == "paper2code":
            print(research.paper_skill())
            return 0
        workspace.check_paths(args.plan, getattr(args, "out", None),
                              *(getattr(args, key, None) for key in
                                ("from_round", "screen", "previous_tree", "from_json")))
        if args.action in ("research", "measure", "screen", "candidates", "history"):
            if args.action == "candidates":
                result = experiment.candidates(args.plan, args.out, args.screen)
            elif args.action in ("measure", "screen"):
                action = research.measure if args.action == "measure" else experiment.screen
                result = action(args.plan, args.out.resolve(), args.execute)
            elif args.action == "history":
                result = lineage.search(read(args.plan), args.query)
            else:
                result = research.prepare(args.plan, args.out, args.from_round)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        plan = read(args.plan)
        if isinstance(plan, dict):
            workspace.check_inputs(args.plan, plan)
        if args.action == "design":
            if args.out.exists():
                raise ValueError("输出计划已存在，请使用新文件名")
            plan = design.generate(plan, args.factors, experiment_type=args.experiment_type)
        review = design.review(plan)
        if review["ok"] and args.action != "design":
            experiment.verify(plan, args.plan)
            review["budget"] = search.budget(plan)
            if args.action == "review":
                review["snapshot_identity"] = monitor.snapshot_identity(plan)
            if "experiment" in plan.get("execution", {}) and not plan.get("confirmation_seeds"):
                review["warnings"].append("未预留独立复评种子，只比较结果，保留基线")
            tree = lineage.load(plan, args.plan, getattr(args, "out", None), args.previous_tree)
            spec = tree["spec"]
            review["experiment_types"] = design.experiment_types(plan, spec)
            if not review["experiment_types"]:
                review["warnings"].append("未记录实验类型，建议按候选方案填写 experiment_types")
            if not spec:
                review["warnings"].append("未独立填写改善需求，实验树将沿用研究目标和假设")
            elif any(r["need"].strip() == spec["need"].strip() for r in tree["rounds"]):
                review["warnings"].append("本轮改善需求与历史重复，请说明新问题或复验理由")
        if args.action == "review" or not review["ok"]:
            print(json.dumps(review,ensure_ascii=False,indent=2))
            return 0 if review["ok"] else 2
        root = args.out.resolve()
        if "execution" in plan:
            cfg = plan["execution"]
            if not isinstance(cfg,dict) or not isinstance(cfg.get("source"),str) or not cfg["source"].strip():
                raise ValueError("计划中的 execution.source 必须是非空源码路径")
            cfg["source"] = str((args.plan.resolve().parent / cfg["source"]).resolve())
        if args.action == "design":
            workspace.write_json(root,plan)
            print(root)
            return 0
        if args.next_check:
            monitor.timepoint(args.next_check)
        if args.action == "run":
            if args.execute and any("运行前需明确预期方向与反证条件" in v for v in plan["hypotheses"].values()):
                raise ValueError("执行前请补充研究假设、预期方向和反证条件")
            if not args.execute:
                jobs = scheduler.run_plan(plan, root)
                print(json.dumps({"dry_run": True, "jobs": [j["id"] for j in jobs],
                                  "confirmation_seeds": plan.get("confirmation_seeds", []),
                                  "budget": review["budget"]}, ensure_ascii=False))
                return 0
            try:
                scheduler.run_plan(plan, root, execute=True)
            except scheduler.ResourcesPending:
                # Publish the persisted queue before returning the retryable exit code.
                pass
        if (root/"plan.json").exists() and read(root/"plan.json") != plan:
            raise ValueError("输出目录属于不同计划，请更换目录")
        if args.action == "snapshot" and args.from_json:
            if (root / "manifest.json").exists():
                raise ValueError("外部重放请写入独立目录，保护实际运行记录")
            raw = monitor.import_snapshot(plan, read(args.from_json))
            if raw.get("identity_warning"):
                print(raw["identity_warning"], file=sys.stderr)
        else:
            raw = monitor.local_state(root)
            if all(j["stage"]=="completed" for j in raw["jobs"]):
                try:
                    raw["rows"] = evaluator.collect(plan,root)
                    raw["verified"] = True
                except (ValueError,OSError) as exc:
                    raw.update(verified=False, validation_error=str(exc))
        state = publish.publish(plan,raw,root,args.next_check,tree=tree,note=args.note,
                                executed=args.action == "run")
        n = len(state["jobs"])
        print(f"训练 {state['trained']}/{n} · 评测 {state['evaluated']}/{n} · 复用 {state['reused']}")
        print(root/"index.html")
        if "decision" in state:
            decision = state["decision"]
            print(decision["reason"])
        if state.get("eta"):
            print("建议复查",state["eta"]["suggested_check"],"（仅估算）")
        if state["waiting_for_resources"]:
            reason = state.get("validation_error") or next(
                (j["error"] for j in state["jobs"] if j.get("waiting_for_resources")), "")
            raise scheduler.ResourcesPending(reason)
        if state.get("validation_error"):
            raise ValueError(state["validation_error"])
        if any(j["stage"] in ("failed","unknown","blocked") for j in state["jobs"]):
            return 1
        if not state["complete"] and state["evaluated"] == n:
            print("最终统计或配对尚未通过，见 report.md", file=sys.stderr)
            return 1
        return 0
    except scheduler.ResourcesPending as exc:
        print("GPU 资源不可用，调度器已退出。资源可用后用原 --execute 命令接续。", exc, file=sys.stderr)
        return 3
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"AutoAblation · {exc}",file=sys.stderr)
        return 2
