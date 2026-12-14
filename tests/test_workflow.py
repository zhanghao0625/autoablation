import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import cli, monitor, publish, scheduler, workspace

FIXTURE = Path(__file__).resolve().parent / "fixture/plan.json"
STAMP = "2025-01-01T12:00:00+08:00"


class TestWorkflow(unittest.TestCase):
    def setUp(self):
        self.plan=cli.read(FIXTURE)
        self.jobs=scheduler.run_plan(self.plan, Path("unused"))
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)/"trial"
        self.addCleanup(self.temp.cleanup)

    def call(self,*args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(list(map(str,args)))

    def snap(self,jobs):
        return monitor.summarize(self.plan,{"jobs":jobs,"generated_at":STAMP})

    def test_measure_rejects_invalid_budgets_before_preparing_jobs(self):
        path = self.root.parent / "request.json"
        for iterations in (None, "120", 0, -1, 1.5, True):
            with self.subTest(iterations=iterations):
                workspace.write_json(path, {**self.plan, "training": {"iterations": iterations}})
                self.assertEqual(self.call("measure", path, "--out", self.root), 2)
        for resources in (None, {"max_runs": 1}, {"gpus_per_run": -1}):
            with self.subTest(resources=resources):
                workspace.write_json(path, {**self.plan, "resources": resources})
                self.assertEqual(self.call("measure", path, "--out", self.root), 2)
        self.assertFalse(self.root.exists())

    def test_duplicate_config_keys_cannot_silently_override_input(self):
        path = self.root.parent / "plan.json"
        path.write_text('{"training":{"iterations":100,"iterations":1}}')
        with self.assertRaisesRegex(ValueError, "JSON 键重复"):
            workspace.read_json(path)
        factors = '{"sine":[true],"sine":[false,true]}'
        self.assertEqual(self.call("design", FIXTURE, "--factors", factors, "--out", self.root), 2)
        self.assertFalse(self.root.exists())

    def test_managed_goal_reuses_one_report_across_measurements_and_rounds(self):
        with patch.object(workspace, "GOALS", self.root.parent.resolve() / "workspaces"):
            goal = workspace.new_goal(self.plan["project"], "对比拟合精度")
            pilot = goal / "pilot"
            first, second, third = (goal / "rounds" / f"round{i:02d}" for i in (1, 2, 3))
            record = {
                "project": self.plan["project"], "baseline": self.plan["baseline"],
                "train_seeds": self.plan["train_seeds"], "training": self.plan["training"],
                "metrics": {"rmse": {"by_seed": {str(seed): 1 for seed in self.plan["train_seeds"]}}},
            }
            workspace.write_text(pilot / "details.html", "local evidence")
            html = publish.measurement_report(self.plan, record, pilot, note="基线记录")
            self.assertEqual(html, goal / "index.html")
            self.assertIn('"supplement": "pilot/details.html"', html.read_text())
            raw = {"jobs": self.jobs, "generated_at": STAMP}
            publish.publish(self.plan, raw, first)
            first_tree = workspace.read_json(first / "tree.json")
            later = {**self.plan, "round": "round02"}
            publish.publish(later, raw, second, tree=first_tree)
            newer_snapshot = {**raw, "generated_at": "2025-01-02T12:00:00+08:00"}
            publish.publish(self.plan, newer_snapshot, first)
            self.assertEqual(workspace.read_json(goal / ".dashboard.json")["experiment"]["plan"]["round"],
                             later["round"])
            # An external round without an imported tree still has a higher round number.
            publish.publish({**self.plan, "round": "round03"}, raw, third)
            report_inode = html.stat().st_ino
            publish.publish(later, newer_snapshot, second, tree=first_tree)
            self.assertEqual(html.stat().st_ino, report_inode)
            publish.measurement_report(self.plan, record, pilot, note="更新基线记录")
            state = workspace.read_json(goal / ".dashboard.json")
            self.assertEqual(state["experiment"]["plan"]["round"], "round03")
            self.assertIn("更新基线记录", html.read_text())
            self.assertEqual(list(goal.rglob("index.html")), [html])
            with self.assertRaisesRegex(ValueError, "evaluation"):
                publish.measurement_report({**self.plan, "evaluation": None}, record, pilot)

    def test_eta(self):
        js=self.jobs[:3]
        for ix,j in enumerate(js[:2]):
            j.update(stage="training", host="x", gpus=[ix], step=120 - [20, 40][ix], seconds_per_step=6)
        # A queued 12-minute job follows the 2-minute lane and a 3-minute startup.
        eta = monitor.estimate(js, {"startup_minutes": 3, "evaluation_minutes": 4})
        self.assertEqual(eta["training_minutes"], 17)
        self.assertEqual(eta["evaluation_minutes"], 4)

    def test_gpu_conflict(self):
        for j in self.jobs[:2]:
            j.update(stage="training",host="x",gpus=[3,4])
        state=self.snap(self.jobs)
        self.assertEqual(state["jobs"][0]["stage"],"unknown")
        self.assertIsNone(state["eta"])

    def test_busy_gpu_exit_and_resume(self):
        path = self.root.parent / "plan.json"
        self.plan["execution"]["source"] = str(FIXTURE.parent / "source")
        self.plan["resources"]["gpus_per_run"] = 1
        workspace.write_json(path, self.plan)
        args = ("run", path, "--out", self.root, "--execute")
        with patch.object(scheduler, "_free", return_value=[]):
            self.assertEqual(self.call(*args), 3)
            self.assertEqual(self.call("snapshot", path, "--out", self.root), 3)
            pilot = self.root.parent / "pilot"
            self.assertEqual(self.call("measure", path, "--out", pilot, "--execute"), 3)
            self.assertFalse((pilot / "measurement.json").exists())
        state = cli.read(self.root / "status.json")
        self.assertTrue(state["waiting_for_resources"])
        self.assertFalse(state["complete"])
        self.assertIsNone(state["eta"])
        self.assertTrue(all(j["stage"] == "queued" and j["smoke_attempt"] == 0 for j in state["jobs"]))
        with patch.object(scheduler, "_free", return_value=[0, 1, 2]):
            self.assertEqual(self.call(*args), 0)
        state = cli.read(self.root / "status.json")
        self.assertFalse(state["waiting_for_resources"])
        self.assertTrue(state["complete"])
        self.assertTrue(all(j["smoke_attempt"] == j["attempt"] == 1 for j in state["jobs"]))

    def test_require_explicit_timezone(self):
        with self.assertRaises(ValueError):
            monitor.timepoint("2025-01-01T12:00:00")
        self.assertIsNotNone(monitor.timepoint(STAMP).tzinfo)

    def test_counts_and_partial(self):
        self.jobs[0].update(stage="completed",step=120,outputs=["model.json"])
        self.jobs[1].update(stage="training",attempt=2)
        obs=self.snap(self.jobs[:-1])
        self.assertEqual(len(obs["jobs"]),12)
        self.assertEqual(obs["reused"], 0)
        self.plan["variants"]["linear"]["source"] = "reuse"
        self.assertEqual(self.snap(self.jobs[3:])["reused"], 3)
        self.assertEqual(obs["evaluated"],0)
        self.assertEqual(obs["jobs"][-1]["stage"],"unknown")
        with self.assertRaises(ValueError):
            self.snap(self.jobs[3:]+self.jobs[3:4])

    def test_replay_rejects_invalid_identity_steps_or_stage(self):
        for fields in ({"seed": False}, {"step": 1.5}, {"stage": "unrecognized"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.snap([{**self.jobs[0], **fields}])

    def test_external_snapshot_requires_matching_portable_plan_identity(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["review", str(FIXTURE)]), 0)
        identity = json.loads(output.getvalue())["snapshot_identity"]
        source = self.root.parent / "raw.json"
        path = self.root.parent / "plan.json"
        args = ("snapshot", path, "--from-json", source, "--out", self.root)
        self.plan["execution"]["source"] = "/another/machine/source"
        workspace.write_json(path, self.plan)
        for job in self.jobs:
            job.update(stage="completed", step=job["total"], outputs=self.plan["evaluation"]["required_outputs"])
        rows = [dict(variant=j["variant"], seed=j["seed"], rmse=2, mae=1) for j in self.jobs]
        raw = dict(jobs=self.jobs, generated_at=STAMP, rows=rows, verified=True)
        for conflict in ({"project": "other"}, {"round": "other"}, {"plan_digest": "other"}):
            with self.subTest(conflict=conflict):
                workspace.write_json(source, {**raw, **conflict})
                self.assertEqual(self.call(*args), 2)
                self.assertFalse(self.root.exists())
        workspace.write_json(source, {**raw, **identity})
        for change in ({"dataset": "other"}, {"evaluation": {**self.plan["evaluation"], "checkpoint": "other"}}):
            with self.subTest(change=change):
                workspace.write_json(path, {**self.plan, **change})
                self.assertEqual(self.call(*args), 2)
                self.assertFalse(self.root.exists())
        workspace.write_json(path, self.plan)
        self.assertEqual(self.call(*args), 0)
        state = cli.read(self.root / "status.json")
        self.assertTrue(state["complete"])
        self.assertEqual({k: state[k] for k in identity}, identity)
        for missing in ({}, {"project": self.plan["project"], "round": self.plan["round"]}):
            with self.subTest(missing=missing):
                workspace.write_json(source, {**raw, **missing, "decision": {"after": "quad"}})
                self.assertEqual(self.call(*args), 1)
                state = cli.read(self.root / "status.json")
                self.assertFalse(state["verified"])
                self.assertFalse(state["complete"])
                self.assertNotIn("decision", state)
                self.assertIn("未核验", state["identity_warning"])
                self.assertIn(state["identity_warning"], (self.root / "report.md").read_text())
                self.assertFalse(cli.read(self.root / "analysis.json")["groups"])

    def test_notes_are_written_only_after_validation(self):
        source = self.root.parent / "raw.json"
        raw = {"jobs": self.jobs, "generated_at": STAMP}
        args = ("snapshot", FIXTURE, "--from-json", source, "--out", self.root)
        workspace.write_json(source, {**raw, "jobs": self.jobs + self.jobs[:1]})
        self.assertEqual(self.call(*args, "--note", "错误记录"), 2)
        self.assertFalse(self.root.exists())
        workspace.write_json(source, raw)
        self.assertEqual(self.call(*args, "--note", "首条记录"), 0)
        self.assertEqual(self.call(*args, "--note", "最新记录"), 0)
        text = (self.root / "研究进度.md").read_text()
        self.assertEqual(text.count("首条记录"), 1)
        self.assertEqual(text.count("最新记录"), 1)
        self.assertEqual(cli.read(self.root / "tree.json")["rounds"][-1]["progress_note"], "最新记录")

    def test_inert_html_and_incomplete_report(self):
        self.plan["objective"]="</script><script>alert(1)</script>"
        obs=publish.publish(self.plan,{"jobs":self.jobs,"generated_at":STAMP},self.root)
        self.assertFalse(obs["complete"])
        html=(self.root/"index.html").read_text()
        self.assertNotIn(self.plan["objective"],html)
        self.assertNotIn("<!--DATA-->",html)
        self.assertIn("暂缓比较",(self.root/"report.md").read_text())

    def test_verified_complete_pairs_required_before_reporting(self):
        for job in self.jobs:
            job.update(stage="completed", step=job["total"], outputs=self.plan["evaluation"]["required_outputs"])
        rows = [dict(variant=j["variant"], seed=j["seed"], rmse=2, mae=1) for j in self.jobs]
        raw = dict(jobs=self.jobs, generated_at=STAMP, rows=rows, verified=True)
        self.assertTrue(publish.publish(self.plan, raw, self.root)["complete"])
        for invalid in ({"verified":False}, {"rows":rows[1:]}, {"rows":rows + rows[:1]},
                        {"rows":[{**rows[0],"mae":True}] + rows[1:]}):
            with self.subTest(invalid=invalid):
                state = publish.publish(self.plan, {**raw, **invalid}, self.root)
                self.assertFalse(state["complete"])
                summary = cli.read(self.root / "analysis.json")
                self.assertFalse(summary["complete"])
                self.assertFalse(summary["contrasts"])
                self.assertIn("暂缓比较", (self.root / "report.md").read_text())
                arms = cli.read(self.root / "tree.json")["rounds"][-1]["arms"]
                self.assertTrue(all(a["effect"] == "pending" for a in arms if a["id"] != "linear"))

    def test_completed_ablation_can_still_show_a_regression(self):
        plan = cli.read(FIXTURE)
        plan.update(train_seeds=[10, 11], baseline="old", objective="检验去除二次项对误差的影响",
                    hypotheses={"H1": "去除二次项不会增加误差"},
                    variants={v: {"source": "train", "quadratic": v == "old"} for v in ("old", "new")},
                    contrasts=[{"kind": "remove_one", "hypothesis": "H1", "weights": {"new": 1, "old": -1}}],
                    experiment_types={"new": "ablation"})
        jobs = scheduler.run_plan(plan, self.root)
        for job in jobs:
            job.update(stage="completed", step=job["total"], outputs=plan["evaluation"]["required_outputs"])
        rows = [{"variant": v, "seed": seed, "rmse": value, "mae": value}
                for v, value in (("old", 1), ("new", 2)) for seed in plan["train_seeds"]]
        raw = {"jobs": jobs, "generated_at": STAMP, "verified": True, "rows": rows}
        tree = {"project": plan["project"], "goal": plan["objective"], "rounds": [],
                "spec": {"directions": {"rmse": "min", "mae": "min"}}}
        state = publish.publish(plan, raw, self.root, tree=tree)
        self.assertTrue(state["complete"])
        arm = cli.read(self.root / "tree.json")["rounds"][-1]["arms"][-1]
        self.assertEqual((arm["experiment_type"], arm["effect"]), ("ablation", "worse"))
        self.assertEqual(arm["deltas"], {"rmse": 1, "mae": 1})

    def test_generate_validate_only(self):
        path=self.root/"grid.json"
        self.assertEqual(self.call("design", FIXTURE, "--factors",'{"sine":[true],"quadratic":[true]}',
                                   "--experiment-type","ablation","--out",path),0)
        self.assertEqual(len(cli.read(path)["variants"]),4)
        self.assertEqual(set(cli.read(path)["experiment_types"].values()), {"ablation"})
        self.assertEqual(self.call("review",path),0)
        workspace.write_json(path, {**cli.read(path), "example_only": True})
        self.assertEqual(self.call("run", path, "--out", self.root/"blocked", "--execute"), 2)
        self.assertFalse((self.root/"blocked").exists())

    def test_end_to_end_and_refuse_tampering(self):
        args=("run",FIXTURE,"--out",self.root)
        self.assertEqual(self.call(*args),0)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.call(*args,"--execute"),0)
        self.assertTrue(cli.read(self.root/"status.json")["complete"])
        snap=cli.read(self.root/"analysis.json")
        with (self.root / "metrics.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual({r["variant"]: r["experiment_type"] for r in rows},
                         {"linear": "", "sine": "ablation", "quad": "ablation", "both": "ablation"})
        self.assertEqual(len(snap["contrasts"]),3)
        self.assertLess(snap["groups"]["both"]["rmse"]["mean"],snap["groups"]["linear"]["rmse"]["mean"])
        self.assertEqual(self.call(*args,"--execute"),0)
        self.assertTrue(all(j["attempt"]==1 for j in cli.read(self.root/"jobs.json")))
        (self.root/"jobs"/"linear-s0"/"trials.csv").write_text("trial_id\n999\n")
        self.assertNotEqual(self.call("snapshot",FIXTURE,"--out",self.root),0)
        self.assertFalse(cli.read(self.root/"status.json")["complete"])


if __name__=="__main__":
    unittest.main()
