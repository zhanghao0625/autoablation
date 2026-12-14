import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from autoablation import evaluator, partymimic, scheduler


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class PartyMimicTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.job = self.root / "train/18a-s0"
        write(self.job / "command.sh", "bash train.sh output 2\\,5 args")
        write(self.job / "host", "yz-ai-4090-02")
        self.header = "iteration,it_per_s,nonfinite,wm_loss,pi_loss,sim_rew\n"
        self.csv = self.job / "train_log.csv"
        write(self.csv, self.header + "".join(f"{i},10,0,1,2,3\n" for i in range(1, 101)) + "101,1")
        write(self.root / "diagnostic/baseline-per-seed.csv",
              "group,seed,success_pct\n16d,1,95.0\n17a,1,94.0\n")
        write(self.root / "diagnostic/continuity-validation.csv",
              "pair,seed,group,over2_pct\n17a,pooled,16d,2.5\n17a,pooled,17a,5.0\n")
        write(self.root / "baseline.ok", "ok")

    def snapshot(self):
        data = partymimic.collect(self.root)
        json.dumps(data, allow_nan=False)
        return data

    def test_progress(self):
        data = self.snapshot()
        self.assertEqual(len(data["jobs"]), 12)
        job = data["jobs"][0]
        self.assertEqual((job["step"], job["stage"], job["seconds_per_step"]), (100, "training", .1))
        self.assertEqual(job["gpus"], [2, 5])
        self.assertEqual(len(job["curve"]), 20)
        self.assertEqual(job["curve"][-1]["step"], 100)
        self.assertEqual(data["jobs"][1]["attempt"], 0)
        self.assertEqual(data["jobs"][1]["stage"], "queued")
        self.assertEqual(data["rows"], [dict(variant="16d", seed=1, success_pct=95.0)])
        self.assertEqual(data["continuity"][0]["over2_pct"], 2.5)
        self.assertFalse(data["verified"])

    def test_failed_attempt_and_correct_exit_gate(self):
        archive = self.root / "retries-1305/18a-s0-initial"
        write(archive / "driver.log", "CUDA out of memory")
        write(archive / "exit_code", "1")
        write(self.root / "training-yz-ai-4090-02.exit", "1")
        write(self.root / "validated-yz-ai-4090-02.exit", "0")
        data = self.snapshot()
        self.assertEqual(data["jobs"][0]["attempt"], 2)
        self.assertEqual(data["jobs"][0]["retries"][0]["error"], "显存不足")
        self.assertEqual(data["checks"]["training"]["baiduyun2"], 0)

    def test_stale_and_nonfinite(self):
        os.utime(self.csv, (1, 1))
        self.assertEqual(self.snapshot()["jobs"][0]["stage"], "unknown")
        write(self.csv, self.header + "50,5,1,nan,2,3\n")
        self.assertEqual(self.snapshot()["jobs"][0]["stage"], "failed")

    def test_final_verification_rejects_missing_seed(self):
        def table(arms):
            return "group,seed," + ",".join(partymimic.METRICS) + "\n" + "".join(
                f"{a},{i}" + ",1" * len(partymimic.METRICS) + "\n" for a in arms for i in range(3))

        write(self.root / "preflight.ok", "ok")
        for name in partymimic.SMOKES:
            write(self.root / "smoke" / (name + ".exit"), "0")
        for name in ("evaluation", "validated-yz-ai-4090-02", "training-yz-ai-4090-03"):
            write(self.root / (name + ".exit"), "0")
        write(self.root / "diagnostic/baseline-per-seed.csv", table(["16d"]))
        write(self.root / "per-seed.csv", table(partymimic.ARMS))
        for arm in partymimic.ARMS:
            for seed in range(3):
                job = self.root / "train" / f"{arm}-s{seed}"
                write(job / "train_log.csv", self.header + "30000,10,0,1,2,3\n")
                write(job / "exit_code", "0")
                write(job / "ckpt_030000.pt", "checkpoint")
        with patch.object(partymimic, "_results", return_value=["contact", "torque", "tracking", "fall"]):
            data = self.snapshot()
            self.assertTrue(data["verified"])
            self.assertEqual(len(data["rows"]), 15)
            write(self.root / "per-seed.csv", table(partymimic.ARMS).replace("18a,1,", "18a,2,"))
            self.assertFalse(self.snapshot()["verified"])

    def test_evaluation_requires_final_artifacts(self):
        write(self.csv, self.header + "30000,10,0,1,2,3\n")
        write(self.job / "exit_code", "0")
        self.assertEqual(self.snapshot()["jobs"][0]["stage"], "failed")
        write(self.job / "ckpt_030000.pt", "checkpoint")
        write(self.root / "tracking/18a-s0/030000/summary.json", '{"count":1769,"passed":1716}')
        write(self.root / "evaluation.log", "\n".join(
            f"finished {k} 18a-s0" for k in ("fall", "tracking", "contact", "torque")))
        self.assertEqual(self.snapshot()["jobs"][0]["stage"], "evaluating")
        for entry in ("fall/18a-s0-030000.npz", "torque/18a-s0.npz",
                      "torque/18a-s0-timeline.npz", "contacts/18a-s0.npz"):
            path = self.root / entry
            path.parent.mkdir(exist_ok=True)
            with zipfile.ZipFile(path, "w") as z:
                for k in ("trial_id", "trial_ids", "actual", "reference", "numeric_valid",
                          "ground_force", "initial", "peak_by_joint", "peak_5ms", "vel"):
                    z.writestr(k + ".npy", b"header")
        self.assertEqual(self.snapshot()["jobs"][0]["stage"], "completed")
        write(self.root / "torque/18a-s0.npz", "interrupted")
        write(self.root / "evaluation.exit", "1")
        self.assertEqual(self.snapshot()["jobs"][0]["stage"], "failed")


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "run"
        self.plan = {"variants": {"base": {"source": "reuse"}, "arm": {"source": "train"}},
                     "train_seeds": [2], "training": {"iterations": 5},
                     "evaluation": {"primary": ["score"], "required_outputs": ["proof"],
                                    "pair_by": ["train_seed", "trial_id"]}}
        self.d = self.root / "jobs/arm-s2"
        self.base = self.root / "jobs/base-s2"
        self.out = self.d / "attempt-001/out"
        write(self.root / "jobs.json", json.dumps([dict(id="arm-s2", variant="arm", seed=2,
              step=5, total=5, stage="completed", attempt=1, outputs=["proof"])]))
        write(self.out.parent / "result.json", json.dumps(dict(id="arm-s2", stage="completed", attempt=1,
                                                               exit_codes={"train": 0, "evaluate": 0})))
        write(self.out / "proof", "ok")
        for d in (self.base, self.d, self.out):
            write(d / "metrics.json", '{"score":2.5}')
            write(d / "trials.csv", "train_seed,trial_id\n2,x\n2,y\n")

    def test_import_including_reuse(self):
        write(self.base / "trials.csv", "trial_id\ny\nx\n")
        self.assertEqual(evaluator.collect(self.plan, self.root), [
            dict(variant="base", seed=2, score=2.5), dict(variant="arm", seed=2, score=2.5)])

    def test_missing_or_mismatched_ids(self):
        for values in ("", "2,z\n2,y", "2,x\n2,x", "1,x\n2,y", "2,x\n2,"):
            with self.subTest(values=values):
                write(self.base / "trials.csv", "train_seed,trial_id\n" + values)
                with self.assertRaises(ValueError):
                    evaluator.collect(self.plan, self.root)

    def test_invalid_metrics(self):
        for value in ('{"score":NaN}', '{"score":true}', '{"score":1,"score":2}', '{}'):
            write(self.base / "metrics.json", value)
            with self.assertRaises(ValueError):
                evaluator.collect(self.plan, self.root)

    def test_reject_missing_and_modified_attempt(self):
        write(self.out / "proof", "")
        with self.assertRaises(ValueError):
            evaluator.collect(self.plan, self.root)
        write(self.out / "proof", "ok")
        write(self.out / "metrics.json", '{"score":0.1}')
        with self.assertRaises(ValueError):
            evaluator.collect(self.plan, self.root)

    def test_local_scheduler_joint(self):
        tmp = self.root.parent
        write(tmp / "project/test.py", "print('ok')")
        plan = dict(self.plan, variants={"base": {"source": "train"}, "arm": {"source": "train"}},
                    resources={"hosts": ["local"], "gpus_per_run": 0},
                    execution={"source": str(tmp / "project"), "smoke": [sys.executable, "test.py"],
                               "train": [sys.executable, "test.py"],
                               "evaluate": [sys.executable, "-c",
                               "from pathlib import Path; import os; d=Path(os.environ['AA_OUTPUT_DIR']);"
                               "import json;(d/'metrics.json').write_text(json.dumps(dict(score=2.5)));"
                               "(d/'proof').write_text('valid');(d/'trials.csv').write_text('trial_id\\nx\\ny\\n')"]})
        target = tmp / "integrated"
        scheduler.run_plan(plan, target, execute=True)
        self.assertEqual(len(evaluator.collect(plan, target)), 2)
        write(target / "source/test.py", "pass")
        with self.assertRaises(ValueError):
            evaluator.collect(plan, target)


if __name__ == "__main__":
    unittest.main()
