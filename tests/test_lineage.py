"""Exercise the experiment tree through snapshots, without launching any workloads."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from autoablation import cli, lineage, scheduler, workspace

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
R18 = EXAMPLES / "vbot_recovery/round18/plan.json"
MINI = EXAMPLES / "mini/plan.json"
STAMP = "2026-12-14T14:00:00+08:00"


class LineageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root / "plan.json"
        self.sidecar = self.plan.with_suffix(".tree.json")

    def call(self, code, *args):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            actual = cli.main(list(map(str, args)))
        self.assertEqual(actual, code, stream.getvalue())
        return stream.getvalue()

    def snapshot(self, path, out, *args):
        jobs = scheduler.run_plan(cli.read(path), out)
        raw = self.root / "input.json"
        workspace.write_json(raw, {"jobs": jobs, "generated_at": STAMP})
        self.call(0, "snapshot", path, "--out", out, "--from-json", raw, *args)
        return cli.read(out / "tree.json")

    def test_reused_parent_is_not_duplicated_and_unverified_arms_are_pending(self):
        out = self.root / "round18"
        tree = self.snapshot(R18, out)
        self.assertEqual([r["round"] for r in tree["rounds"]], ["round16", "round17", "round18"])
        r16, r17, r18 = tree["rounds"]
        for r in (r17, r18):
            self.assertEqual(r["parent"], {"round": "round16", "variant": "16d"})
        self.assertEqual({a["id"] for a in r18["arms"]}, {"18a", "18b", "18c", "18d"})
        self.assertEqual({a["effect"] for a in r18["arms"]}, {"pending"})
        self.assertEqual(r18["hypotheses"], cli.read(R18)["hypotheses"])
        self.assertEqual({a["id"]: a["hypothesis_ids"] for a in r18["arms"]},
                         {"18a": ["H1"], "18b": ["H2"], "18c": ["H1", "H2"], "18d": ["H1"]})
        self.assertTrue(all(a["need"] for r in tree["rounds"] for a in r["arms"]))
        effects = {a["id"]: a["effect"] for r in (r16, r17) for a in r["arms"]}
        self.assertEqual((effects["16d"], effects["17a"]), ("better", "worse"))
        html = (out / "index.html").read_text(encoding="utf-8")
        payload = html.split('<script id="data" type="application/json">')[1].split("</script>")[0]
        self.assertEqual(json.loads(payload)["tree"], tree)
        self.assertEqual(self.snapshot(R18, out), tree)

    def test_progress_keeps_last_note_and_waits_for_verification(self):
        out = self.root / "round18"
        out.mkdir()
        (out/"研究进度.md").write_text("## 2026-12-14T12:30:00+08:00\n\n准备短训\n"
                                   "## 2026-12-14T13:00:00+08:00\n\n目前在训。\n", encoding="utf-8")
        tree = self.snapshot(R18, out)
        r16, r17, r18 = tree["rounds"]
        self.assertIn("16d", r16["progress_note"])
        self.assertIn("17a", r17["progress_note"])
        self.assertEqual(r18["progress_note"], "目前在训。")
        self.assertIn("训练完成 0/12", r18["progress_summary"])
        self.assertEqual(self.snapshot(R18, out), tree)
        state = {"jobs": [{"stage": "completed"}], "trained": 1, "evaluated": 1, "complete": False}
        self.assertIn("评测齐全 1/1", lineage._progress(state))
        self.assertIn("等待最终核验", lineage._progress(state))
        state["verified"] = True
        self.assertIn("待核验统计与配对结果", lineage._progress(state))
        state["complete"] = True
        self.assertIn("结果已核验", lineage._progress(state))

    def test_legacy_plan_uses_hypotheses_without_guessing_metric_directions(self):
        plan = cli.read(MINI)
        workspace.write_json(self.plan, plan)
        self.assertTrue(json.loads(self.call(0, "review", self.plan))["warnings"])
        context = lineage.load(plan, self.plan)
        state = {"complete": True, "verified": True, "jobs": []}
        tree = lineage.build(plan, state, {"complete": True}, context)
        self.assertEqual(tree["goal"], plan["objective"])
        self.assertEqual(len(tree["rounds"]), 1)
        self.assertEqual(tree["rounds"][0]["user_goals"], [])
        arms = {a["id"]: a for a in tree["rounds"][0]["arms"]}
        self.assertEqual(arms["linear"]["hypothesis_ids"], [])
        self.assertEqual(arms["both"]["hypothesis_ids"], ["H1", "H2"])
        self.assertEqual(arms["quad"]["need"], plan["hypotheses"]["H1"])
        self.assertEqual(arms["both"]["effect"], "neutral")

    def test_distinct_user_goals_and_round_local_hypotheses_survive_replay(self):
        plan = cli.read(MINI)
        workspace.write_json(self.plan, plan)
        spec = {
            "project": plan["project"], "round": plan["round"], "need": "本轮实验问题",
            "needs": {v: v + " 改善需求" for v in plan["variants"]},
            "user_goals": [{"text": "先降低预测误差"},
                           {"text": "后续再比较成本", "status": "pending", "recorded_at": STAMP}],
            "history": [
                {"round": "legacy", "need": "旧轮次", "arms": [{"id": "a", "need": "旧方案"}]},
                {"round": "pilot", "need": "此前需求", "hypotheses": {"H1": "此前的假设"},
                 "user_goals": [{"text": "此前目标"}],
                 "arms": [{"id": "b", "need": "此前方案", "hypothesis_ids": ["H1"]}]},
            ],
        }
        workspace.write_json(self.sidecar, spec)
        out = self.root / "current"
        tree = self.snapshot(self.plan, out)
        legacy, pilot, current = tree["rounds"]
        self.assertEqual(legacy["user_goals"], [])
        self.assertEqual(legacy["hypotheses"], {})
        self.assertEqual(legacy["arms"][0]["hypothesis_ids"], [])
        self.assertEqual(pilot["hypotheses"], {"H1": "此前的假设"})
        self.assertEqual(pilot["arms"][0]["hypothesis_ids"], ["H1"])
        self.assertEqual(pilot["user_goals"], [{"text": "此前目标", "status": "active"}])
        self.assertEqual(current["hypotheses"], plan["hypotheses"])
        self.assertEqual(current["user_goals"], [{"text": "先降低预测误差", "status": "active"},
                                                 spec["user_goals"][1]])
        self.assertEqual(self.snapshot(self.plan, out), tree)
        self.assertEqual(self.snapshot(out / "plan.json", out), tree)
        self.assertEqual(cli.read(self.sidecar), spec)

    def test_reject_malformed_goals_and_out_of_round_hypothesis_references(self):
        plan = cli.read(MINI)
        workspace.write_json(self.plan, plan)
        spec = {"project": plan["project"], "round": plan["round"], "need": "改进预测",
                "needs": {v: v for v in plan["variants"]}}
        for goals in [None, {}, ["目标"], [{}], [{"text": "  "}], [{"text": "目标", "status": "done"}],
                      [{"text": "目标", "recorded_at": 0}],
                      [{"text": "目标", "recorded_at": "2026-12-14T14:00:00"}]]:
            with self.subTest(goals=goals):
                workspace.write_json(self.sidecar, {**spec, "user_goals": goals})
                self.call(2, "review", self.plan)
        for hypotheses, refs in [([], []), ({"H0": ""}, []), ({}, ["H1"]), ({"H0": "旧假设"}, ["H1"]),
                                 ({"H0": "旧假设"}, ["H0", "H0"]), ({}, [[]]), ({}, "H0")]:
            with self.subTest(hypotheses=hypotheses, refs=refs):
                prior = {"round": "pilot", "need": "此前需求", "hypotheses": hypotheses,
                         "arms": [{"id": "a", "need": "此前方案", "hypothesis_ids": refs}]}
                workspace.write_json(self.sidecar, {**spec, "history": [prior]})
                self.call(2, "review", self.plan)

    def test_previous_tree_import_then_local_replay(self):
        first = self.root / "first"
        prior = self.snapshot(MINI, first)
        plan = cli.read(MINI)
        plan.update(round="round02", baseline="both")
        plan["variants"]["both"]["source"] = "reuse"
        workspace.write_json(self.plan, plan)
        previous = ("--previous-tree", first / "tree.json")
        self.call(2, "review", self.plan, *previous)  # A new branch needs an explicit goal.
        spec = cli.read(MINI.with_suffix(".tree.json"))
        spec.pop("goal")
        spec["needs"].pop("both")
        spec.update(round="round02", need="检验移除单个特征的影响",
                    parent={"round": "round01", "variant": "both"})
        workspace.write_json(self.sidecar, spec)
        self.call(0, "review", self.plan, *previous)
        out = self.root / "second"
        tree = self.snapshot(self.plan, out, *previous)
        self.assertEqual(tree["goal"], prior["goal"])
        self.assertEqual(tree["rounds"][:-1], prior["rounds"])
        self.assertEqual(tree["rounds"][-1]["need"], spec["need"])
        self.assertEqual(tree["rounds"][-1]["parent"], spec["parent"])
        self.assertNotIn("both", [a["id"] for a in tree["rounds"][-1]["arms"]])
        self.assertEqual(self.snapshot(self.plan, out), tree)
        # The output directory itself holds enough context to replay a saved snapshot.
        self.call(0, "snapshot", out / "plan.json", "--out", out, "--from-json", out / "status.json")
        self.assertEqual(cli.read(out / "tree.json"), tree)

    def test_local_tree_overrides_example_without_modifying_it(self):
        workspace.write_json(self.plan, cli.read(R18))
        example = cli.read(R18.with_suffix(".tree.json"))
        workspace.write_json(self.sidecar, example)
        local = self.plan.with_suffix(".tree.local.json")
        workspace.write_json(local, {**example, "need": "本地轮次目标"})
        self.assertEqual(lineage.load(cli.read(self.plan), self.plan)["spec"]["need"], "本地轮次目标")
        self.assertEqual(cli.read(self.sidecar), example)
        workspace.write_json(local, {})
        self.call(2, "review", self.plan)

    def test_reject_bad_branches_before_publishing(self):
        workspace.write_json(self.plan, cli.read(R18))
        for edit in [
            lambda s: s.update(project="unrelated"),
            lambda s: s.update(need=" "),
            lambda s: s["needs"].pop("18c"),
            lambda s: s["needs"].update(extra="not in plan"),
            lambda s: s["directions"].update(stable_s_p50="min"),
            lambda s: s["directions"].update(over2_pct="bad"),
            lambda s: s["parent"].update(variant="16a"),
            lambda s: s["parent"].update(round="round19"),
            lambda s: s["history"][0].update(parent={"round": "round17", "variant": "17a"}),
            lambda s: s["history"][0]["arms"][-1].pop("evidence"),
            lambda s: s["history"][0]["arms"][1].update(id="16a"),
            lambda s: s["history"].append(s["history"][0]),
            lambda s: s.update(started_at="2026-12-14T07:00:00+08:00"),
        ]:
            spec = cli.read(R18.with_suffix(".tree.json"))
            edit(spec)
            with self.subTest(spec=spec["round"], mutation=edit):
                workspace.write_json(self.sidecar, spec)
                self.call(2, "review", self.plan)

    def test_reject_foreign_or_conflicting_history(self):
        first = self.root / "first"
        self.snapshot(MINI, first)
        self.call(2, "review", R18, "--previous-tree", first / "tree.json")
        out = self.root / "out"
        self.snapshot(R18, out)
        self.call(2, "review", R18, "--previous-tree", out / "tree.json")

    def test_corrupt_saved_context_is_reported_before_publish(self):
        out = self.root / "out"
        tree = self.snapshot(MINI, out)
        html = (out / "index.html").read_bytes()
        for bad in [{"rounds": [None]}, {"rounds": 1}, {"spec": []}, {"spec": "x"}]:
            with self.subTest(bad=bad):
                workspace.write_json(out / "tree.json", {**tree, **bad})
                self.call(2, "snapshot", out / "plan.json", "--out", out, "--from-json", out / "status.json")
                self.assertEqual((out / "index.html").read_bytes(), html)
