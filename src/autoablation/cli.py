"""Run once, snapshot once, or resume a finite queue. No background polling."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import (
    design,
    evaluator,
    lineage,
    monitor,
    partymimic,
    publish,
    scheduler,
    workspace,
)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def arguments(argv):
    parser = argparse.ArgumentParser(description="AutoAblation · 实验计划、执行和快照")
    modes = parser.add_subparsers(dest="action", required=True)
    for cmd, desc in [("review","审查实验设计"), ("design","按因素生成实验矩阵"),
                      ("run","预览任务，显式 --execute 后执行或接续"), ("snapshot","只读采集和生成报告")]:
        p = modes.add_parser(cmd, help=desc)
        p.add_argument("plan", type=Path)
        if cmd != "design":
            p.add_argument("--previous-tree", type=Path, help="上一轮导出的 tree.json，首次接续时指定")
        if cmd == "design":
            p.add_argument("--factors",required=True, type=json.loads)
            p.add_argument("--out", required=True, type=Path)
        if cmd in ("run","snapshot"):
            p.add_argument("--out", type=Path, required=True)
            p.add_argument("--next-check", help="已在对话中核验的下次唤醒时间，ISO 8601 含时区")
            p.add_argument("--note", help="在本轮研究进度中追加一条记录")
        if cmd == "run":
            p.add_argument("--execute",action="store_true",help="仅用于受信任的本地计划，允许执行命令")
        if cmd == "snapshot":
            source = p.add_mutually_exclusive_group()
            source.add_argument("--from-json", type=Path, help="重放已有的采集文件")
            source.add_argument("--source", help="PartyMimic R18 数据绝对路径")
            p.add_argument("--host", help="SSH 别名，不指定则读取本地目录")
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    try:
        plan = read(args.plan)
        if args.action == "design":
            if args.out.exists():
                raise ValueError("输出计划已存在，请使用新文件名")
            plan = design.generate(plan,args.factors)
        review = design.review(plan)
        if review["ok"] and args.action != "design":
            tree = lineage.load(plan, args.plan, getattr(args, "out", None), args.previous_tree)
            spec = tree["spec"]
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
            jobs = scheduler.run_plan(plan,root,execute=args.execute)
            if not args.execute:
                print(json.dumps({"dry_run":True,"jobs":[j["id"] for j in jobs]},ensure_ascii=False))
                return 0
        elif args.host and not args.source:
            raise ValueError("--host 需要同时提供 --source")
        if (root/"plan.json").exists() and read(root/"plan.json") != plan:
            raise ValueError("输出目录属于不同计划，请更换目录")
        if args.action=="snapshot" and args.from_json:
            raw = read(args.from_json)
        elif plan.get("adapter") == "partymimic":
            if not args.source:
                raise ValueError("请指定 --source 或 --from-json")
            raw = (monitor.read_remote(args.host,args.source,plan["resources"]["hosts"])
                   if args.host else partymimic.collect(Path(args.source)))
        else:
            if getattr(args,"source",None):
                raise ValueError("--source 仅供 PartyMimic 适配器使用")
            raw = monitor.local_state(root)
            if all(j["stage"]=="completed" for j in raw["jobs"]):
                try:
                    raw["rows"] = evaluator.collect(plan,root)
                    raw["verified"] = True
                except (ValueError,OSError) as exc:
                    raw.update(verified=False, validation_error=str(exc))
        state = publish.publish(plan,raw,root,args.next_check,tree=tree,note=args.note)
        n = len(state["jobs"])
        print(f"训练 {state['trained']}/{n} · 评测 {state['evaluated']}/{n} · 复用 {state['reused']}")
        print(root/"index.html")
        if state.get("eta"):
            print("建议复查",state["eta"]["suggested_check"],"（仅估算）")
        if state.get("validation_error"):
            raise ValueError(state["validation_error"])
        if any(j["stage"] in ("failed","unknown","blocked") for j in state["jobs"]):
            return 1
        if not state["complete"] and state["evaluated"] == n:
            print("最终统计或配对尚未通过，见 report.md", file=sys.stderr)
            return 1
        return 0
    except (ValueError,KeyError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
        print(f"AutoAblation · {exc}",file=sys.stderr)
        return 2
