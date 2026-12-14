"""Exercise the real local command path. No GPUs, SSH or network needed."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src import monitor, scheduler, workspace

WORKER = """
import json, sys, os, time
from pathlib import Path

stage, case = sys.argv[1:]
out = Path(os.environ['AA_OUTPUT_DIR'])
seed = int(os.environ['AA_SEED'])
attempt = int(os.environ['AA_ATTEMPT'])
if stage == 'smoke':
    if case == 'smoke-fail' and seed == 1:
        sys.exit(2)
    (out / 'smoke').touch()
elif stage == 'train':
    assert not (out / 'smoke').exists()
    if case == 'concurrent':
        # Wait for a second worker, which can only happen when execution overlaps.
        ready = out.parents[2] / ('ready-' + str(seed))
        ready.touch()
        for _ in range(200):
            if len(list(ready.parent.glob('ready-*'))) >= 2: break
            time.sleep(.01)
        else: sys.exit(7)
    if case == 'retry' and seed == 1 and attempt == 1 or case == 'always-oom':
        sys.exit('CUDA out of memory')
    if case == 'gpu':
        assert os.environ['CUDA_VISIBLE_DEVICES'] == '2,4'
    Path('worker.py').write_text('raise ValueError("modified")')
    (out/'model').write_text(str(seed))
    if case == 'premature': (out/'metrics.json').write_text('{}')
else:
    assert (out/'model').read_text() == str(seed)
    if case != 'missing':
        (out/'artifacts').mkdir()
        (out/'artifacts'/'summary').write_text('yes')
    (out/'metrics.json').write_text(json.dumps({'score':float('nan') if case=='nan' else seed+1}))
    if case == 'duplicate':
        (out/'metrics.json').write_text('{"score":1,"score":2}')
"""


class ExecutionTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.src = self.base / "source"
        self.src.mkdir()
        (self.src / "worker.py").write_text(WORKER)
        self.root = self.base / "run"
        self.plan = {
            "train_seeds": [0, 1], "training": {"iterations": 12},
            "variants": {"base": {"source": "reuse"}, "new": {"source": "train"}},
            "resources": {"hosts": ["localhost"], "gpus_per_run": 0},
            "execution": {"source": str(self.src), "max_parallel": 2, "max_retries": 1},
            "evaluation": {"required_outputs": ["model", "artifacts"]},
        }
        self.case("normal")

    def case(self, case):
        for phase in ("smoke", "train", "evaluate"):
            self.plan["execution"][phase] = [sys.executable, "worker.py", phase, case]

    def run_jobs(self):
        return scheduler.run_plan(self.plan, self.root, execute=True)

    def test_dry_run_and_ssh_opt_in(self):
        self.plan["resources"]["hosts"] = ["unreachable"]
        jobs = scheduler.run_plan(self.plan, self.root)
        self.assertEqual([j["id"] for j in jobs], ["new-s0", "new-s1"])
        with self.assertRaisesRegex(ValueError, "ssh=true"):
            self.run_jobs()
        self.plan["example_only"] = True
        with self.assertRaisesRegex(ValueError, "Read-only"):
            self.run_jobs()
        self.assertFalse(self.root.exists())

    def test_metrics_must_come_from_evaluator(self):
        self.case("premature")
        self.assertTrue(all(j["stage"]=="failed" and "independent evaluator" in j["error"]
                            for j in self.run_jobs()))

    def test_concurrent_and_resume(self):
        self.case("concurrent")
        jobs = self.run_jobs()
        self.assertTrue(all(j["stage"] == "completed" and j["attempt"] == 1 for j in jobs))
        self.assertEqual((self.src / "worker.py").read_text(), WORKER)
        self.assertEqual(jobs, self.run_jobs())
        self.assertEqual(jobs, json.loads((self.root / "jobs.json").read_text()))
        self.plan["training"]["iterations"] = 42
        with self.assertRaises(ValueError):
            self.run_jobs()

    def test_git_snapshot_includes_edits_and_preserves_manifest(self):
        subprocess.run(["git", "init", "-q", str(self.src)], check=True)
        subprocess.run(["git", "-C", str(self.src), "add", "worker.py"], check=True)
        (self.src / "worker.py").write_text(WORKER + "\n# working copy")
        (self.src / ".gitignore").write_text("secret\n")
        (self.src / "secret").write_text("ignored")
        (self.src / "untracked").write_text("new file")
        self.run_jobs()
        self.assertIn("working copy", (self.root / "source/worker.py").read_text())
        self.assertIn("untracked", workspace.verify(self.root)["files"])
        self.assertFalse((self.root / "source/secret").exists())
        (self.root / "source/worker.py").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "Snapshot content"):
            self.run_jobs()

    def test_failed_smoke_blocks_all_formal_training(self):
        self.case("smoke-fail")
        jobs = self.run_jobs()
        self.assertEqual([j["stage"] for j in jobs], ["queued", "failed"])
        self.assertTrue(all(j["attempt"] == 0 for j in jobs))

    def test_oom_preserves_failed_attempt(self):
        self.case("retry")
        jobs = self.run_jobs()
        self.assertEqual([j["attempt"] for j in jobs], [1, 2])
        self.assertEqual(jobs[1]["stage"], "completed")
        d = self.root / "jobs/new-s1"
        self.assertIn("OOM", (d / "attempt-001/result.json").read_text())
        retries = monitor.local_state(self.root)["jobs"][1]["retries"]
        self.assertEqual(len(retries), 1)
        self.assertIn("OOM", retries[0]["error"])
        self.assertEqual(json.loads((d / "metrics.json").read_text()), {"score": 2})
        self.assertEqual(jobs, self.run_jobs())

    def test_oom_budget_is_finite(self):
        self.case("always-oom")
        jobs = self.run_jobs()
        self.assertTrue(all(j["stage"] == "failed" and j["attempt"] == 2 for j in jobs))
        self.assertEqual(jobs, self.run_jobs())

    def test_invalid_results_do_not_publish(self):
        for case in ("missing", "nan", "duplicate"):
            with self.subTest(case=case):
                self.root = self.base / case
                self.case(case)
                self.assertTrue(all(j["stage"] == "failed" for j in self.run_jobs()))
                self.assertFalse((self.root / "jobs/new-s0/metrics.json").exists())

    def test_gpu_reservation_and_busy_resume(self):
        self.plan["resources"]["gpus_per_run"] = 2
        self.case("gpu")
        with patch.object(scheduler, "_free", return_value=[2, 4]):
            host, _, leases, _ = scheduler._reserve(self.root, ["localhost"], 2)
            self.assertEqual(host, "localhost")
            with self.assertRaisesRegex(scheduler.ResourcesPending, "No idle GPU"):
                self.run_jobs()
            jobs = json.loads((self.root / "jobs.json").read_text())
            self.assertTrue(all(j["stage"] == "queued" and j["waiting_for_resources"] for j in jobs))
            for lease in leases:
                lease.rmdir()
            self.assertTrue(all(j["stage"] == "completed" and not j["waiting_for_resources"]
                                for j in self.run_jobs()))

    def test_ambiguous_attempt_is_never_resubmitted(self):
        self.plan["train_seeds"] = [0]
        with patch.object(scheduler, "_command", side_effect=ConnectionError("Disconnected")):
            jobs = self.run_jobs()
        self.assertEqual(jobs[0]["stage"], "unknown")
        self.assertEqual(jobs, self.run_jobs())

    def test_lock_and_traversal(self):
        with workspace.exclusive_run(self.root):
            with self.assertRaisesRegex(RuntimeError, "scheduler"):
                self.run_jobs()
        self.plan["variants"]["../invalid"] = {"source": "train"}
        with self.assertRaises(ValueError):
            self.run_jobs()

    def test_nvidia_smi_skips_active_and_occupied_cards(self):
        data = "0, 0, 11\n1, 101, 0\n2, 5, 0\n3, 100, 0\n4, 5, 0\n"
        with patch.object(scheduler.subprocess, "check_output", return_value=data):
            self.assertEqual(scheduler._free("localhost"), [2, 4])

    def test_interrupted_job_is_not_launched_again(self):
        self.plan["train_seeds"] = [0]
        jobs = self.run_jobs()
        jobs[0]["stage"] = "evaluating"
        workspace.write_json(self.root / "jobs.json", jobs)
        with patch.object(scheduler, "_command") as command:
            jobs = self.run_jobs()
            self.assertEqual(jobs[0]["stage"], "unknown")
            command.assert_not_called()

    def test_ssh_quoted_without_network(self):
        with patch.object(scheduler.subprocess, "run", return_value=subprocess.CompletedProcess([], 255)) as proc:
            argv = ["python3", "file name", "case; echo unexpected"]
            with self.assertRaises(ConnectionError):
                scheduler._command("remote", argv, self.src, {}, self.src / "test.log", 5)
            command = proc.call_args.args[0]
            self.assertEqual(command[0], "ssh")
            self.assertIn("'case; echo unexpected'", command[-1])
            self.assertFalse(list(self.src.glob(".shared-*")))


if __name__ == "__main__":
    unittest.main()
