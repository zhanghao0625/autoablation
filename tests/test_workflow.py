import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from autoablation import cli, monitor, publish, scheduler, workspace

BASE = Path(__file__).resolve().parents[1]
R18 = BASE/"examples/vbot_recovery/round18/plan.json"
MINI = BASE/"examples/mini/plan.json"
STAMP = "2026-12-14T13:00:00+08:00"


class TestWorkflow(unittest.TestCase):
    def setUp(self):
        self.plan=cli.read(R18)
        self.jobs=scheduler.run_plan(self.plan, Path("unused"))
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)/"trial"
        self.addCleanup(self.temp.cleanup)

    def call(self,*args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(list(map(str,args)))

    def snap(self,jobs):
        return monitor.summarize(self.plan,{"jobs":jobs,"generated_at":STAMP})

    def test_eta(self):
        js=self.jobs[:3]
        for ix,j in enumerate(js[:2]):
            j.update(stage="training",host="x",gpus=[ix*2,ix*2+1],step=30000-[1200,2400][ix],seconds_per_step=.1)
        # A queued 30k job starts on the 2-minute lane. Add 3 min startup.
        eta=monitor.estimate(js,self.plan["timing"])
        self.assertEqual(eta["training_minutes"],55)
        self.assertEqual(eta["evaluation_minutes"],22)

    def test_gpu_conflict(self):
        for j in self.jobs[:2]:
            j.update(stage="training",host="x",gpus=[3,4])
        state=self.snap(self.jobs)
        self.assertEqual(state["jobs"][0]["stage"],"unknown")
        self.assertIsNone(state["eta"])

    def test_require_explicit_timezone_and_reject_bad_host(self):
        with self.assertRaises(ValueError):
            monitor.timepoint("2026-12-14T13:00:00")
        with self.assertRaises(ValueError):
            monitor.read_remote("not-listed","/tmp",["x"])

    def test_counts_and_partial(self):
        self.jobs[0].update(stage="completed",step=30000,outputs=["fall"])
        self.jobs[1].update(stage="training",attempt=2)
        obs=self.snap(self.jobs[:-1])
        self.assertEqual(len(obs["jobs"]),12)
        self.assertEqual(obs["reused"],3)
        self.assertEqual(obs["evaluated"],0)
        self.assertEqual(obs["jobs"][-1]["stage"],"unknown")
        with self.assertRaises(ValueError):
            self.snap(self.jobs+self.jobs[:1])

    def test_replay_rejects_invalid_identity_steps_or_stage(self):
        for fields in ({"seed": False}, {"step": 1.5}, {"stage": "unrecognized"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.snap([{**self.jobs[0], **fields}])

    def test_notes_are_written_only_after_validation(self):
        source = self.root.parent / "raw.json"
        raw = {"jobs": self.jobs, "generated_at": STAMP}
        args = ("snapshot", R18, "--from-json", source, "--out", self.root)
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

    def test_paired_subsets_do_not_leak_into_interaction(self):
        ev = self.plan["evaluation"]
        rows = [{"variant":v,"seed":seed,**{k:1 for k in ev["checks"]+ev["descriptive"]}}
                for v in self.plan["variants"] for seed in self.plan["train_seeds"]]
        paired = [{"variant":v,"seed":seed,"pair":arm,"valid":10+idx,
                   **{k:(3 if v==arm else idx) for k in ev["primary"]}}
                  for idx,arm in enumerate(["18a","18b","18c","18d"])
                  for v in ("16d",arm) for seed in range(3)]
        _, result=publish.paired_report(self.plan,{"rows":rows,"continuity":paired})
        self.assertTrue(result["complete"])
        self.assertEqual(result["paired"]["18a"]["over2_pct"]["mean"],3)
        self.assertEqual(result["paired"]["18b"]["over2_pct"]["mean"],2)
        self.assertNotIn("over2_pct",result["contrasts"][0]["metrics"])
        for j in self.jobs:
            j.update(stage="completed", step=j["total"], outputs=ev["required_outputs"])
        raw={"jobs":self.jobs,"generated_at":STAMP,"rows":rows,"continuity":paired,"verified":True}
        self.assertTrue(publish.publish(self.plan,raw,self.root)["complete"])
        for bad in ({"valid": 1.5}, {"seed": False}, {"over2_pct": 101}, {"over2_pct": True}):
            with self.subTest(bad=bad):
                broken = [{**paired[0], **bad}] + paired[1:]
                state=publish.publish(self.plan,{**raw,"continuity":broken},self.root)
                self.assertFalse(state["complete"])
                self.assertFalse(cli.read(self.root/"analysis.json")["complete"])
                self.assertIn("暂缓比较",(self.root/"report.md").read_text())
                self.assertTrue(all(a["effect"]=="pending" for a in cli.read(self.root/"tree.json")["rounds"][-1]["arms"]))
        paired[0]["valid"]=1
        _, result=publish.paired_report(self.plan,{"rows":rows,"continuity":paired})
        self.assertNotIn("18a",result["paired"])

    def test_generate_validate_only(self):
        path=self.root/"grid.json"
        self.assertEqual(self.call("design", MINI, "--factors",'{"sine":[true],"quadratic":[true]}',"--out",path),0)
        self.assertEqual(len(cli.read(path)["variants"]),4)
        self.assertEqual(self.call("review",path),0)
        self.assertEqual(self.call("run",R18,"--out",self.root/"blocked","--execute"),2)
        self.assertFalse((self.root/"blocked").exists())

    def test_end_to_end_and_refuse_tampering(self):
        args=("run",MINI,"--out",self.root)
        self.assertEqual(self.call(*args),0)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.call(*args,"--execute"),0)
        self.assertTrue(cli.read(self.root/"status.json")["complete"])
        snap=cli.read(self.root/"analysis.json")
        self.assertEqual(len(snap["contrasts"]),3)
        self.assertLess(snap["groups"]["both"]["rmse"]["mean"],snap["groups"]["linear"]["rmse"]["mean"])
        self.assertEqual(self.call(*args,"--execute"),0)
        self.assertTrue(all(j["attempt"]==1 for j in cli.read(self.root/"jobs.json")))
        (self.root/"jobs"/"linear-s0"/"trials.csv").write_text("trial_id\n999\n")
        self.assertNotEqual(self.call("snapshot",MINI,"--out",self.root),0)
        self.assertFalse(cli.read(self.root/"status.json")["complete"])


if __name__=="__main__":
    unittest.main()
