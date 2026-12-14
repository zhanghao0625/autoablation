"""End-to-end module selection using small, local, deterministic jobs."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from src import cli, design, experiment, research, workspace


WORKER = """
import json, os, sys
from pathlib import Path
from settings import score, cost
out = Path(os.environ['AA_OUTPUT_DIR'])
params = json.loads(os.environ['AA_VARIANT_JSON'])
assert set(params) == {'source', 'gain'}
if sys.argv[1] == 'train':
    (out / 'model').write_text(json.dumps(dict(score=score + params['gain'], cost=cost)))
elif sys.argv[1] == 'evaluate':
    assert score == 1 and cost == 1  # all arms use the control's evaluator
    (out / 'metrics.json').write_text((out / 'model').read_text())
"""


class Experiments(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.base, self.research = self.root / "base", self.root / "research"
        self.design = self.root / "design"
        self.run = self.root / "run"
        self.file = self.root / "request.json"
        self.base.mkdir()
        (self.base / "worker.py").write_text(WORKER)
        (self.base / "settings.py").write_text("score = 1\ncost = 1\n")
        shutil.copytree(self.base, self.research)
        (self.research / "settings.py").write_text("score = 5\ncost = 2\n")
        self.request = {
            "project": "test", "round": "round01", "objective": "提高得分，成本不增加",
            "baseline": "base", "parameters": {"gain": 1},
            "research": {"source": "research", "parameters": {"gain": 3}},
            "directions": {"score": "max", "cost": "min"},
            "execution": {"source": "base", "max_parallel": 3, **{
                k: [sys.executable, "worker.py", k] for k in ("smoke", "train", "evaluate")}},
            "resources": {"hosts": ["localhost"], "gpus_per_run": 0},
            "train_seeds": [3, 4], "confirmation_seeds": [5, 6], "training": {"iterations": 1},
            "evaluation": {"primary": ["score"], "checks": ["cost"], "required_outputs": ["model"]},
        }

    def review_groups(self, previous=None):
        workspace.write_json(self.file, self.request)
        changes = research.prepare(self.file, previous=previous)
        groups = self.request.setdefault("modules", {
            f"{self.request['round']}_{i:02}": {"changes": [key]}
            for i, key in enumerate(changes, 1)})
        for group in groups.values():
            group.update(hypothesis="增加有效输入可提高得分", metric="score",
                         dependencies=[], falsifier="得分没有增加")
        workspace.write_json(self.file, self.request)

    def split(self, out=None, previous=None):
        workspace.write_json(self.file, self.request)
        if not out:
            return research.prepare(self.file, previous=previous)
        with tempfile.TemporaryDirectory() as tmp:
            self.request["research"].update(metrics_confirmed=True, diagnosis="核对参数影响",
                                            test_note="合成测试")
            self.review_groups(previous)
            path = Path(tmp) / "review"
            research.prepare(self.file, path, previous)
            self.request.pop("modules")
            return experiment.candidates(path / "research.json", out)

    def execute(self, expected=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            code = cli.main(["run", str(self.design / "plan.json"), "--out", str(self.run), "--execute"])
        self.assertEqual(code, expected, stream.getvalue())

    def handoff(self):
        self.request["research"].update(metrics_confirmed=True, diagnosis="检查得分和成本的取舍",
                                        test_note="使用固定输入核对代码逻辑")
        self.review_groups()
        root = self.root / "handoff"
        research.prepare(self.file, root)
        return root / "research.json"

    def test_measure_control_then_create_candidates_from_reviewed_research(self):
        workspace.write_json(self.file, self.request)
        pilot = self.root / "pilot"
        result = research.measure(self.file, pilot, False)
        self.assertEqual(result["jobs"], ["base-s3", "base-s4"])
        self.assertFalse(pilot.exists())
        with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["measure", str(self.file), "--out", str(pilot), "--execute"]), 0)
        baseline = workspace.read_json(pilot / "measurement.json")
        self.assertEqual(json.loads(output.getvalue()), baseline)
        self.assertEqual(baseline["metrics"]["score"]["mean"], 2)
        self.assertIn('"verified": true', (pilot / "index.html").read_text())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["measure-report", str(self.file), "--out", str(pilot)]), 0)
        self.assertIn('"verified": false', (pilot / "index.html").read_text())
        self.assertEqual(baseline, workspace.read_json(pilot / "measurement.json"))
        self.assertFalse((pilot / "baseline.json").exists())
        self.request["research"]["measurement"] = "pilot/measurement.json"
        path = self.handoff()
        packet = research.checked(path)
        self.assertFalse((path.parent / "plan.json").exists())
        self.assertNotIn("variants", packet["settings"])
        self.assertIn("score = 5", (path.parent / "changes.diff").read_text())
        self.assertIn("score", (path.parent / "research.md").read_text())
        self.assertEqual(packet["research"]["measurement"], baseline)
        (self.research / "settings.py").write_text("score = 999")
        names = experiment.candidates(path, self.design)
        self.assertEqual(list(names), list(packet["modules"]))
        plan = cli.read(self.design / "plan.json")
        self.assertEqual(len(plan["variants"]), len(names) + 1)
        self.assertNotIn("research", plan)
        self.execute()
        self.assertEqual((self.run / "baseline/settings.py").read_text(), "score = 5\ncost = 1\n")

    def test_research_needs_agreed_metrics_and_observations_or_reason(self):
        data = self.request["research"]
        data.update(diagnosis="检查得分", metrics_confirmed=False)
        for key, msg in [("test_note", "基线测量"), ("metrics_confirmed", "确定主指标")]:
            workspace.write_json(self.file, self.request)
            with self.assertRaisesRegex(ValueError, msg):
                research.prepare(self.file, self.design)
            self.assertFalse(self.design.exists())
            data[key] = "尚无可运行的评测器" if key == "test_note" else True
        self.review_groups()
        research.prepare(self.file, self.design)
        self.assertTrue(cli.read(self.design / "review.json")["verified"])

    def test_from_round_replaces_only_the_reviewed_pilot(self):
        workspace.write_json(self.file, self.request)
        pilot = research.measure(self.file, self.root / "pilot", True)
        self.request["research"]["measurement"] = "pilot/measurement.json"
        experiment.candidates(self.handoff(), self.design)
        self.execute()
        winner = cli.read(self.run / "baseline.json")
        self.request.pop("modules")
        self.request["round"] = "round02"
        self.review_groups(self.run)
        inherited = self.root / "inherited"
        research.prepare(self.file, inherited, self.run)
        record = research.checked(inherited / "research.json")["research"]
        self.assertEqual(record["measurement"]["round"], "round01")
        self.assertEqual(record["measurement"]["baseline"], winner["variant"])
        self.assertEqual(record["measurement"]["metrics"]["score"]["mean"], 6)
        self.assertEqual(record["pilot_digest"], workspace.plan_digest(pilot))

        # A different file must match the new baseline and the current protocol.
        path = self.root / "pilot/measurement.json"
        current = dict(pilot, baseline=winner["variant"], parameters=winner["parameters"],
                       source_digest=winner["source_digest"])
        out = self.root / "explicit"
        for bad in (dict(pilot, project="unrelated"), dict(pilot, metrics={}),
                    dict(current, source_digest="wrong"), dict(current, training={"iterations": 2})):
            workspace.write_json(path, bad)
            with self.assertRaisesRegex(ValueError, "基线测量"):
                research.prepare(self.file, out, self.run)
            self.assertFalse(out.exists())
        workspace.write_json(path, current)
        research.prepare(self.file, out, self.run)
        self.assertEqual(research.checked(out / "research.json")["research"]["measurement"], current)

    def test_from_round_replays_arm_evidence_and_checks_all_earlier_rounds(self):
        self.request["research"] = {"parameters": {"gain": 0}}
        self.split(self.design)
        self.execute()
        first = self.run
        self.design, self.run = self.root / "next", self.root / "second"
        self.request["round"] = "round02"
        self.request["research"]["parameters"]["gain"] = -1
        self.split(self.design, first)
        self.execute()
        winner, tree = research.successor(self.run, "test")
        self.assertEqual(winner["origin_round"], "round01")
        self.assertEqual(len(tree["rounds"]), 2)
        path = self.run / "tree.json"
        tree["rounds"][-1].pop("metric_display", None)
        workspace.write_json(path, tree)
        self.assertEqual(research.successor(self.run, "test")[1], tree)
        for index, key in [(0, "effect"), (0, "experiment_digest"), (1, "effect"),
                           (1, "experiment_digest"), (1, "deltas"), (1, "paired_stats"),
                           (1, "evidence"), (1, "config")]:
            with self.subTest(round=index, field=key):
                arm = tree["rounds"][index]["arms"][1]
                value = arm.pop(key)
                workspace.write_json(path, tree)
                with self.assertRaisesRegex(ValueError, "实验树"):
                    research.successor(self.run, "test")
                arm[key] = value
        tree["rounds"].pop(0)
        workspace.write_json(path, tree)
        with self.assertRaisesRegex(ValueError, "历史"):
            research.successor(self.run, "test")

    def test_reject_handoff_changed_after_review(self):
        path = self.handoff()
        for name in ("source/settings.py", "modified/settings.py", "changes.diff", "research.json", "review.json"):
            with self.subTest(name=name):
                file = path.parent / name
                original = file.read_bytes()
                file.write_text("{}" if name.endswith(".json") else "edited")
                with self.assertRaises(ValueError):
                    experiment.candidates(path, self.design)
                self.assertFalse(self.design.exists())
                file.write_bytes(original)

    def test_individually_invalid_python_changes_must_stay_together(self):
        (self.base / "settings.py").write_text("score = (\n    1\n)\ncost = 1\n")
        (self.research / "settings.py").write_text("score = [\n    1\n][0]\ncost = 1\n")
        with self.assertRaisesRegex(ValueError, "语法错误"):
            self.handoff()
        self.request["modules"] = {"syntax": {"changes": ["settings.py#1", "settings.py#2"]},
                                   "gain": {"changes": ["param:gain"]}}
        self.assertEqual(len(research.checked(self.handoff())["modules"]), 2)

    def test_paper_route_preserves_evidence_without_copying_notes_to_plan(self):
        self.request["research"].update(method="paper2code", paper="example-paper")
        with self.assertRaisesRegex(ValueError, "reproduction_notes"):
            self.handoff()
        (self.root / "notes.md").write_text("复现说明和未明确的设置")
        self.request["research"]["reproduction_notes"] = "notes.md"
        path = self.handoff()
        self.assertIn("复现说明", research.checked(path)["research"]["reproduction_notes"])
        experiment.candidates(path, self.design)
        self.assertNotIn("复现说明", (self.design / "plan.json").read_text())

    def test_skill_downloads_only_when_missing(self):
        def clone(argv, **kwargs):
            self.assertEqual(argv[3], research.PAPER2CODE_REPO)
            path = Path(argv[-1]) / "skills/paper2code"
            for name in ("SKILL.md", "scripts/fetch_paper.py", "scripts/extract_structure.py",
                         "pipeline/01_paper_acquisition.md", "pipeline/02_contribution_identification.md",
                         "pipeline/03_ambiguity_audit.md", "pipeline/04_code_generation.md",
                         "pipeline/05_walkthrough_notebook.md"):
                (path / name).parent.mkdir(exist_ok=True, parents=True)
                (path / name).write_text("mock")
        with patch.dict("os.environ", HOME=str(self.root), CODEX_HOME=str(self.root / ".codex")), \
                patch("src.research.subprocess.run", side_effect=clone) as fetch:
            entry = research.paper_skill()
            self.assertTrue(entry.is_file())
            self.assertEqual(research.paper_skill(), entry)
            fetch.assert_called_once()

    def test_split_execute_promote_and_inherit_only_winner(self):
        self.assertEqual(list(self.split()), ["settings.py#1", "settings.py#2", "param:gain"])
        self.assertFalse(self.design.exists())
        self.split(self.design)
        (self.base / "settings.py").write_text("raise RuntimeError()")
        self.execute()
        self.execute()
        tree = cli.read(self.run / "tree.json")
        winner = cli.read(self.run / "baseline.json")
        self.assertEqual(winner["decision"]["eligible"], ["round01_01", "round01_03"])
        self.assertEqual(winner["variant"], "round01_01")
        self.assertEqual(winner["parameters"], {"gain": 1})
        self.assertEqual((self.run / "baseline/settings.py").read_text(), "score = 5\ncost = 1\n")
        self.assertEqual((self.research / "settings.py").read_text(), "score = 5\ncost = 2\n")
        self.assertEqual((self.base / "settings.py").read_text(), "raise RuntimeError()")
        self.assertTrue(all(j["attempt"] == 1 for j in cli.read(self.run / "jobs.json")))
        self.assertNotIn("from settings import", (self.run / "index.html").read_text())
        self.request["round"] = "round02"
        nxt = self.root / "next"
        self.split(nxt, self.run)
        plan = cli.read(nxt / "plan.json")
        self.assertEqual(plan["baseline"], winner["variant"])
        self.assertEqual(len(plan["variants"]), 3)
        spec = cli.read(nxt / "plan.tree.json")
        self.assertEqual(spec["history"], tree["rounds"])
        self.assertEqual(spec["parent"], {"variant": "round01_01", "round": "round01"})
        (self.run / "baseline/settings.py").write_text("score = 100\ncost = 1\n")
        with self.assertRaisesRegex(ValueError, "基线源码"):
            self.split(None, self.run)

    def test_tradeoff_cannot_promote_and_missing_results_do_not_decide(self):
        self.request["modules"] = {
            "joint": {"changes": ["settings.py#1", "settings.py#2"], "type": "ablation"},
            "gain": {"changes": ["param:gain"]},
        }
        self.split(self.design)
        self.execute()
        arms = cli.read(self.run / "tree.json")["rounds"][0]["arms"]
        self.assertEqual(arms[1]["effect"], "mixed")
        record = cli.read(self.run / "baseline.json")
        self.assertEqual(record["variant"], "gain")
        self.assertEqual(record["parameters"], {"gain": 3})
        self.assertEqual(record["source_digest"], cli.read(self.design / "plan.json")["execution"]["experiment"]["source_digest"])
        (self.run / "jobs/gain-s3/metrics.json").unlink()
        self.execute(2)
        self.assertNotIn("decision", cli.read(self.run / "status.json"))
        with self.assertRaises(ValueError):
            research.successor(self.run, "test")

    def test_no_improvement_keeps_existing_baseline(self):
        self.request["research"] = {"parameters": {"gain": 0}}
        self.split(self.design)
        self.execute()
        decision = cli.read(self.run / "baseline.json")
        self.assertEqual(decision["variant"], "base")
        self.assertEqual(decision["parameters"], {"gain": 1})
        self.assertEqual(decision["decision"]["eligible"], [])

    def test_grouped_edits_include_additions_deletions_and_replacements(self):
        (self.research / "new.py").write_text("x = 1\n")
        (self.research / "worker.py").unlink()
        self.request["modules"] = {"mod": {"changes": list(self.split()), "type": "ablation"}}
        self.split(self.design)
        plan = cli.read(self.design / "plan.json")
        code = self.root / "trial"
        shutil.copytree(self.base, code)
        params = experiment.materialize(plan, "mod", code)
        self.assertEqual(params["gain"], 3)
        self.assertEqual(workspace.fingerprint(code), workspace.fingerprint(self.research))
        plan["variants"]["mod"]["mod"] = False
        self.assertFalse(design.review(plan)["ok"])

    def test_reject_overlaps_missing_changes_and_unbound_metrics(self):
        for keys in (["missing"], ["settings.py#1"], ["param:gain", "param:gain"]):
            self.request["modules"] = {"bad": {"changes": keys}}
            with self.assertRaises(ValueError):
                self.split(self.design)
            self.assertFalse(self.design.exists())
        self.request.pop("modules")
        self.request["directions"].pop("cost")
        with self.assertRaisesRegex(ValueError, "方向"):
            self.split(self.design)
        self.request["research"] = {"parameters": {"gain": 1}}
        with self.assertRaisesRegex(ValueError, "无需训练"):
            self.split()

    def test_missing_or_overlapping_confirmation(self):
        self.request["confirmation_seeds"] = [3]
        with self.assertRaisesRegex(ValueError, "confirmation_seeds"):
            self.split(self.design)
        self.request.pop("confirmation_seeds")
        self.split(self.design)
        self.execute()
        choice = cli.read(self.run / "baseline.json")
        self.assertEqual(choice["variant"], "base")
        self.assertIn("未预留", choice["decision"]["reason"])
        self.assertFalse((self.run / "confirmation").exists())

    def test_independent_reversal_keeps_baseline(self):
        for folder in (self.research, self.base):
            worker = folder / "worker.py"
            worker.write_text(WORKER.replace("score=score + params['gain']",
                              "score=(score + params['gain']) * (1 if int(os.environ['AA_SEED']) < 5 else -1)"))
        self.split(self.design)
        self.execute()
        choice = cli.read(self.run / "baseline.json")["decision"]
        self.assertEqual(choice["after"], "base")
        self.assertEqual(choice["confirmation"]["effect"], "worse")
        self.assertEqual(len(cli.read(self.run / "confirmation/jobs.json")), 4)
        research.successor(self.run, "test")
        (self.run / "confirmation/jobs/base-s5/metrics.json").write_text("{}")
        with self.assertRaises(ValueError):
            research.successor(self.run, "test")

    def test_inconsistent_candidate_or_worker_receipt_is_blocked(self):
        self.split(self.design)
        plan = cli.read(self.design / "plan.json")
        plan["execution"]["experiment"]["changes"]["settings.py#1"]["lines"] = ["score = 99"]
        self.assertFalse(design.review(plan)["ok"])
        self.execute()
        receipt = self.run / "jobs/base-s3/attempt-001/result.json"
        workspace.write_json(receipt, {**cli.read(receipt), "input_digest": "tampered"})
        self.execute(2)
        self.assertFalse(cli.read(self.run / "status.json")["complete"])

    def test_history_context_pinned_but_user_goals_can_change(self):
        self.split(self.design)
        path = self.design / "plan.tree.json"
        data = cli.read(path)
        data["user_goals"] = [{"text": "检查新约束"}]
        workspace.write_json(path, data)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["review", str(self.design / "plan.json")]), 0)
            workspace.write_json(path, {**data, "repeat_reason": "绕过审查"})
            self.assertNotEqual(cli.main(["review", str(self.design / "plan.json")]), 0)

    def test_snapshot_replay_cannot_select_a_new_baseline(self):
        self.split(self.design)
        self.execute()
        root = self.root / "replay"
        with contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["snapshot", str(self.design / "plan.json"), "--out", str(root),
                             "--from-json", str(self.run / "status.json")])
        self.assertEqual(code, 0)
        self.assertFalse((root / "baseline.json").exists())
        self.assertNotIn("decision", cli.read(root / "status.json"))
