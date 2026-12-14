"""Independent local runs exercise paired grids, screening and immutable handoff."""
import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import cli, evaluator, experiment, research, scheduler, search, workspace


WORKER = """
import json, os, sys
from pathlib import Path
out = Path(os.environ['AA_OUTPUT_DIR'])
if sys.argv[1] == 'train':
    depth = json.loads(os.environ['AA_VARIANT_JSON'])['depth']
    score = depth + int(os.environ['AA_SEED'])
    (out/'model').write_text(json.dumps({'score':score,'cost':int(depth>3)}))
if sys.argv[1] == 'evaluate':
    (out/'metrics.json').write_text((out/'model').read_text())
"""


class SearchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "base"
        self.source.mkdir()
        (self.source / "worker.py").write_text(WORKER)
        self.pilot = self.root / "pilot"
        self.design = self.root / "design"
        self.module = dict(changes=["param:depth"], values=[0, 1, 2, 3, 4],
                           hypothesis="调整参数能提高得分", metric="score",
                           falsifier="得分未提高", dependencies=[])
        self.request = {
            "project": "test", "round": "r01", "objective": "提高得分",
            "baseline": "base", "parameters": {"depth": 0},
            "research": {"diagnosis": "初始值过小", "metrics_confirmed": True,
                         "test_note": "合成数据", "parameters": {"depth": 2}},
            "directions": {"score": "max", "cost": "min"},
            "execution": {"source": "base", "max_parallel": 3, **{
                k: [sys.executable, "worker.py", k] for k in ("smoke", "train", "evaluate")}},
            "resources": {"hosts": ["localhost"]},
            "train_seeds": [0, 1], "confirmation_seeds": [2],
            "training": {"iterations": 100},
            "evaluation": {"primary": ["score"], "checks": ["cost"], "required_outputs": ["model"]},
            "modules": {"depth": self.module},
        }

    def handoff(self):
        file = self.root / "request.json"
        workspace.write_json(file, self.request)
        research.prepare(file, self.root / "review")
        return self.root / "review" / "research.json"

    def run_cli(self, design, run, expected=0, *, snapshot=False):
        args = ["snapshot" if snapshot else "run", str(design / "plan.json"), "--out", str(run)]
        if not snapshot:
            args.append("--execute")
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertEqual(cli.main(args), expected, output.getvalue())
        return cli.read(run / "status.json")

    def test_same_parameter_across_three_rounds_with_snapshot_replay(self):
        previous = None
        for index, depth in enumerate((2, 3, 4), 1):
            name = f"r{index:02}"
            root = self.root / name
            self.request["round"] = name
            self.request["research"]["parameters"]["depth"] = depth
            self.module["values"] = [depth]
            request = self.root / "request.json"
            workspace.write_json(request, self.request)
            research.prepare(request, root / "review", previous)
            experiment.candidates(root / "review/research.json", root / "design")
            previous = root / "run"
            state = self.run_cli(root / "design", previous)
            refresh = self.run_cli(root / "design", previous, snapshot=True)
            self.assertTrue(refresh["complete"])
            self.assertEqual(refresh["decision"], state["decision"])
            record, history = research.successor(previous, "test")
            self.assertEqual(record["parameters"]["depth"], min(depth, 3))
            self.assertEqual(record["origin_round"], "r01" if index == 1 else "r02")
            self.assertEqual(len(history["rounds"]), index)
        candidates = [r["arms"][-1]["id"] for r in history["rounds"]]
        self.assertEqual(len(set(candidates)), 3)

    def test_pilot_ranks_consistent_target_improvement_above_outliers(self):
        self.request["train_seeds"] = [0, 1, 2]
        self.request["confirmation_seeds"] = [3]
        self.request["evaluation"].update(primary=["score", "cost"], checks=[])
        self.module.update(values=[1, 2], search={"iterations": 10, "keep": 1})
        packet = research.checked(self.handoff())
        rows = [dict(variant=arm, seed=i, score=x, cost=cost)
                for arm, scores, cost in [("base", [0, 0, 0], 1),
                                          ("depth_01", [100, -1, -1], 0),
                                          ("depth_02", [5, 5, 5], 1)]
                for i, x in enumerate(scores)]
        groups, *_ = search.expand(packet, rows)
        self.assertEqual(list(groups), ["depth_02"])

    def test_invalid_percent_or_failed_confirmation_stays_incomplete_on_refresh(self):
        self.module.update(values=[2], metric="score_pct")
        self.request["evaluation"]["primary"] = ["score_pct"]
        self.request["directions"] = {"score_pct": "max", "cost": "min"}
        for error, statement in [("score_pct", "score = 101"), ("exited 42", "sys.exit(42)")]:
            with self.subTest(error=error):
                worker = WORKER.replace("'score':score", "'score_pct':score").replace(
                    "    (out/'model')", f"    if depth and int(os.environ['AA_SEED']) == 2: {statement}\n    (out/'model')")
                (self.source / "worker.py").write_text(worker)
                root = self.root / error
                workspace.write_json(self.root / "request.json", self.request)
                research.prepare(self.root / "request.json", root / "review")
                experiment.candidates(root / "review/research.json", root / "design")
                run = root / "run"
                for refresh in (False, True, True):
                    state = self.run_cli(root / "design", run, 2, snapshot=refresh)
                    self.assertFalse(state["complete"] or state["verified"])
                    self.assertIn(error, state["validation_error"])
                    self.assertFalse((run / "baseline.json").exists())
                    self.assertNotIn("decision", state)
                    self.assertFalse(cli.read(run / "analysis.json")["complete"])
                    current = cli.read(run / "tree.json")["rounds"][-1]
                    self.assertNotIn("结果已核验", current["progress_summary"])
                    self.assertEqual(current["arms"][-1]["effect"], "pending")
                    self.assertIn(error, (run / "report.md").read_text())

    def test_confirmation_queue_resumes_without_repeating_formal_jobs(self):
        reserve = scheduler._reserve

        def busy(root, hosts, width):
            if root.name == "confirmation":
                return "", [], [], "GPU busy"
            return reserve(root, hosts, width)

        self.module["values"] = [2]
        experiment.candidates(self.handoff(), self.design)
        run = self.root / "run"
        with patch.object(scheduler, "_reserve", side_effect=busy):
            for refresh in (False, True):
                state = self.run_cli(self.design, run, 3, snapshot=refresh)
                self.assertTrue(state["waiting_for_resources"])
                self.assertFalse(state["complete"])
                self.assertFalse((run / "baseline.json").exists())
        state = self.run_cli(self.design, run)
        self.assertEqual(state["decision"]["after"], "depth_01")
        self.assertTrue(all(j["attempt"] == 1 for j in state["jobs"]))

    def test_read_only_refresh_cannot_recreate_a_missing_or_invalid_decision(self):
        self.module["values"] = [2]
        experiment.candidates(self.handoff(), self.design)
        run = self.root / "run"
        self.run_cli(self.design, run)
        record = run / "baseline.json"
        workspace.write_json(record, [])
        state = self.run_cli(self.design, run, 2, snapshot=True)
        self.assertFalse(state["complete"])
        self.assertEqual(cli.read(record), [])
        record.unlink()
        state = self.run_cli(self.design, run, 2, snapshot=True)
        self.assertNotIn("decision", state)
        self.assertFalse(state["complete"] or record.exists())
        self.assertTrue(self.run_cli(self.design, run)["complete"])
        self.assertEqual(research.successor(run, "test")[0]["variant"], "depth_01")

    def test_refresh_checks_each_stage_once_and_rejects_changed_receipts(self):
        self.module["values"] = [2]
        experiment.candidates(self.handoff(), self.design)
        run = self.root / "run"
        with patch.object(experiment, "verify", wraps=experiment.verify) as verify:
            self.run_cli(self.design, run)
            self.assertEqual([call.args[1] for call in verify.call_args_list], [self.design / "plan.json"])
        with patch.object(evaluator, "collect", wraps=evaluator.collect) as collect:
            self.assertTrue(self.run_cli(self.design, run, snapshot=True)["complete"])
            self.assertEqual([call.args[1] for call in collect.call_args_list], [run, run / "confirmation"])
        receipt = run / "jobs/base-s0/attempt-001/result.json"
        workspace.write_json(receipt, {**workspace.read_json(receipt), "input_digest": "changed"})
        state = self.run_cli(self.design, run, 2, snapshot=True)
        self.assertFalse(state["complete"])
        self.assertNotIn("decision", state)

    def test_screen_then_retrain_survivor(self):
        self.module["search"] = {"iterations": 10, "keep": 1}
        self.request["resources"].update(max_runs=16, max_iterations=700)
        file = self.handoff()
        with self.assertRaisesRegex(ValueError, "screen"):
            experiment.candidates(file, self.design)
        preview = experiment.screen(file, self.pilot)
        self.assertEqual(len(preview["jobs"]), 10)
        self.assertEqual(preview["budget"], {"runs": 16, "iterations": 700})
        self.assertFalse(self.pilot.exists())
        report = experiment.screen(file, self.pilot, True)
        self.assertEqual(report["kept"], ["depth_04"])  # 3 is best among feasible values.
        self.assertEqual(len(report["pruned"]), 3)
        self.assertFalse((self.pilot / "baseline.json").exists())
        experiment.candidates(file, self.design, self.pilot)
        path = self.design / "plan.json"
        plan = workspace.read_json(path)
        self.assertEqual(search.budget(plan), {"runs": 16, "iterations": 700})
        self.assertEqual(plan["training"]["iterations"], 100)
        self.assertEqual(list(plan["variants"]), ["base", "depth_04"])
        plan["execution"]["source"] = str(self.design / "source")
        run = self.root / "full"
        self.run_cli(self.design, run)
        decision = workspace.read_json(run / "baseline.json")
        self.assertEqual(decision["parameters"], {"depth": 3})
        self.assertEqual(decision["decision"]["confirmation"]["seeds"], [2])
        arm = workspace.read_json(run / "tree.json")["rounds"][-1]["arms"][-1]
        self.assertEqual(arm["parameter_group"], {"module": "depth", "value": 3})
        rows = evaluator.collect(plan, run)
        self.assertEqual([x["score"] for x in rows], [0, 1, 3, 4])
        (self.pilot / "jobs/depth_04-s0/metrics.json").write_text("{}")
        with self.assertRaises(ValueError):
            experiment.candidates(file, self.root / "other", self.pilot)

    def test_budget_covers_distinct_points_and_reserves_confirmations_and_retries(self):
        self.module["search"] = {"iterations": 10, "keep": 1}
        self.request["execution"]["max_retries"] = 1
        self.request["resources"].update(max_iterations=1320)
        file = self.handoff()
        preview = experiment.screen(file, self.pilot)
        self.assertEqual([x["value"] for x in preview["points"].values()], [2, 4])
        packet = research.checked(file)
        packet["settings"]["resources"]["max_iterations"] -= 1
        with self.assertRaisesRegex(ValueError, "预算"):
            experiment._plan(packet, pilot=True)

    def test_mixed_screen_preserves_ablations_and_omits_rejected_modules(self):
        self.module["search"] = {"iterations": 10, "keep": 1}
        self.request["parameters"].update(width=0, enabled=False, dropped=False)
        self.request["research"]["parameters"].update(width=2, enabled=True, dropped=True)
        self.request["modules"]["width"] = dict(self.module, changes=["param:width"])
        self.request["modules"]["switch"] = dict(changes=["param:enabled"], hypothesis="启用辅助步骤",
                                                metric="score", falsifier="仍无变化", dependencies=[])
        self.request["modules"]["drop"] = dict(changes=["param:dropped"], reject_reason="缺少机制")
        self.request["resources"]["max_runs"] = 20  # 10 pilot, 8 full and 2 independent.
        packet = research.checked(self.handoff())
        pilot, _ = experiment._plan(packet, pilot=True)
        self.assertEqual(list(pilot["variants"]), ["base", "depth_03", "depth_05", "width_03", "width_05"])
        rows = [dict(variant=v, seed=s, score=i, cost=0)
                for i, v in enumerate(pilot["variants"]) for s in [0, 1]]
        formal, _ = experiment._plan(packet, rows)
        self.assertEqual(list(formal["variants"]), ["base", "depth_05", "width_05", "switch"])
        self.assertNotIn("param:dropped", formal["execution"]["experiment"]["changes"])
        self.assertEqual(search.budget(formal)["runs"], 20)

    def test_source_assignment_grid_and_modified_plan(self):
        (self.source / "parameters.py").write_text("depth = 0  # number\n")
        changed = self.root / "modified"
        shutil.copytree(self.source, changed)
        (changed / "parameters.py").write_text("depth = 2  # number\n")
        self.request["research"].update(source="modified", parameters={})
        self.module["changes"] = ["parameters.py#1"]
        self.module["values"] = [1, 2]
        experiment.candidates(self.handoff(), self.design)
        path = self.design / "plan.json"
        plan = workspace.read_json(path)
        self.assertEqual(len(plan["hypotheses"]), 1)
        folder = self.root / "trial"
        shutil.copytree(self.source, folder)
        experiment.materialize(plan, "depth_01", folder)
        self.assertEqual((folder / "parameters.py").read_text(), "depth = 1  # number\n")
        experiment.verify(plan, path)
        study = plan["execution"]["experiment"]
        next(iter(study["changes"].values()))["lines"] = ["depth = 99\n"]
        study["digest"] = experiment.digest(plan)
        with self.assertRaises(ValueError):
            experiment.verify(plan, path)
        plan["execution"]["source"] = str(self.design / "source")
        with self.assertRaises(ValueError):
            scheduler.run_plan(plan, self.root / "bad", execute=True)
        self.assertFalse((self.root / "bad").exists())

    def test_invalid_grid_and_all_rejected(self):
        packet = research.checked(self.handoff())
        group = packet["modules"]["depth"]
        for values in ([1, 1, 2], [True, 2], [float("inf"), 2], [], [1, 3]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                group["values"] = values
                search.expand(packet)
        group["reject_reason"] = "有依赖，先重新设计"
        with self.assertRaisesRegex(ValueError, "没有通过研究审查"):
            search.expand(packet)
