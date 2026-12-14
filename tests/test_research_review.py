"""Research checks and history are independent of any workload."""
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from src import analysis, experiment, lineage, research, workspace


class ResearchReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.code = self.root / "code"
        self.code.mkdir()
        (self.code / "main.py").write_text("flag = False\n")
        self.module = dict(changes=["param:count"], hypothesis="A larger sample reduces noise",
                           metric="error", falsifier="Error is unchanged or increases", dependencies=[])
        self.request = dict(project="test", baseline="base", round="R1", objective="Reduce error",
                            parameters={"count": 1}, modules={"sample": self.module},
                            training={"iterations": 10}, train_seeds=[0, 1], dataset="d1",
                            execution=dict(source="code", train=["train"], evaluate=["eval"]),
                            directions={"error": "min"}, evaluation=dict(primary=["error"], checkpoint="last"),
                            research=dict(parameters={"count": 2}, diagnosis="Noisy predictions",
                                          metrics_confirmed=True, test_note="Before pilot"))

    def prepare(self):
        request = self.root / "request.json"
        workspace.write_json(request, self.request)
        return research.prepare(request, self.root / "out")

    def test_hypothesis_gate(self):
        for key, value in [("hypothesis", " "), ("metric", "unknown"), ("direction", "max"),
                           ("falsifier", self.module["hypothesis"]), ("dependencies", None),
                           ("dependencies", ["param:other"])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.request["modules"]["sample"] = {**self.module, key: value}
                self.prepare()
        self.request["modules"]["sample"] = self.module
        self.assertEqual(self.prepare()["approved"], ["sample"])
        module = research.checked(self.root / "out/research.json")["modules"]["sample"]
        self.assertEqual(module["direction"], "min")

    def test_no_viable_hypothesis_generates_no_training(self):
        self.request["modules"]["sample"] = dict(changes=["param:count"], reject_reason="Unaffordable")
        receipt = self.prepare()
        self.assertEqual(receipt["approved"], [])
        self.assertEqual(receipt["rejected"], {"sample": "Unaffordable"})
        with self.assertRaisesRegex(ValueError, "候选"):
            experiment.candidates(self.root / "out/research.json", self.root / "plan")
        self.assertFalse((self.root / "plan").exists())

    def test_pilot_checks_measurement_protocol_and_observations(self):
        pilot = dict(**research.protocol(self.request), project="test", baseline="base",
                     parameters={"count": 1}, source_digest=research._digest(self.code),
                     metrics={"error": analysis.summarize_seeds({0: 1, 1: 2})})
        self.request["research"]["measurement"] = "pilot.json"
        for key, value in [("training", {"iterations": 11}), ("train_seeds", [0, 2]),
                           ("evaluation", {"checkpoint": "best"}), ("dataset", "d2"),
                           ("commands", {"train": ["train"], "evaluate": ["other"]}),
                           ("metrics", {"error": analysis.summarize_seeds({0: 1})}),
                           ("parameters", {"count": True}), ("source_digest", "changed")]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "基线测量"):
                workspace.write_json(self.root / "pilot.json", {**pilot, key: value})
                self.prepare()
        workspace.write_json(self.root / "pilot.json", pilot)
        self.request["evaluation"].update(labels={"error": "Error"}, policy={})
        self.assertTrue(self.prepare()["verified"])

    def test_inherited_mismatched_evidence_is_never_presented_as_measurement(self):
        workspace.write_json(self.root / "plan.json", self.request)
        workspace.write_json(self.root / "analysis.json", {"groups": {"base": {}}})
        self.request["train_seeds"] = [1, 2]
        params = self.request["parameters"]
        record = research._record(self.request, self.root, self.code, "base", params, self.root)
        self.assertNotIn("measurement", record)
        self.assertEqual(record["incomparable"], ["train_seeds"])
        del self.request["research"]["test_note"]
        with self.assertRaisesRegex(ValueError, "train_seeds"):
            research._record(self.request, self.root, self.code, "base", params, self.root)

    def test_old_pilot_must_belong_to_the_verified_handoff(self):
        pilot = dict(**research.protocol(self.request), project="test", baseline="base",
                     parameters={"count": 1}, source_digest=research._digest(self.code),
                     metrics={"error": analysis.summarize_seeds({0: 1, 1: 2})})
        self.request["research"]["measurement"] = "pilot.json"
        workspace.write_json(self.root / "pilot.json", pilot)
        packet = {"research": {"measurement": pilot}}
        workspace.write_json(self.root / "research.json", packet)
        study = {"research_digest": workspace.plan_digest(packet)}
        prior = deepcopy(self.request)
        prior["execution"].update(source=str(self.code), experiment=study)
        workspace.write_json(self.root / "plan.json", prior)
        result = {"error": analysis.summarize_seeds({0: 0, 1: 1})}
        workspace.write_json(self.root / "analysis.json", {"groups": {"sample": result}})
        args = self.request, self.root, self.code, "sample", {"count": 2}, self.root
        self.assertEqual(research._record(*args)["measurement"]["metrics"], result)
        workspace.write_json(self.root / "research.json", {**packet, "extra": "changed"})
        with self.assertRaisesRegex(ValueError, "基线测量"):
            research._record(*args)

    def test_percentage_measurements_use_the_same_bounds_as_evaluations(self):
        self.request["evaluation"]["primary"] = ["error_pct"]
        for value in (-1, 101):
            metrics = {"error_pct": analysis.summarize_seeds({0: 50, 1: value})}
            with self.assertRaisesRegex(ValueError, "error_pct"):
                research._check_metrics(self.request, metrics)

    def test_query_and_distinct_evidence(self):
        first = dict(round="R1", need="compare", arms=[dict(id="a", need="keep"),
                     dict(id="b", need="reduce bias", effect="worse", evidence="more errors")])
        second = dict(round="R2", need="regularize", arms=[dict(id="c", need="regularize",
                      run_errors={"c-s1": "OOM"})], parent=dict(round="R1", variant="a"),
                      evidence_from=[dict(round="R1", variant="b")])
        tree = {"rounds": [first, second]}
        self.assertEqual(lineage.search(tree, "BIAS")[0]["variant"], "b")
        result, = lineage.search(tree, "oom")
        self.assertEqual(result["parent"]["variant"], "a")
        self.assertEqual(result["evidence_from"][0]["variant"], "b")
        second["evidence_from"].append(dict(round="R2", variant="c"))
        with self.assertRaisesRegex(ValueError, "evidence_from"):
            lineage.search(tree)

    def test_repeated_change_identified_by_inputs_not_module_name(self):
        plan = deepcopy(self.request)
        plan.update(variants={k: {"source": "train"} for k in ("base", "new")},
                    hypotheses={"H": "improve"}, contrasts=[dict(weights={"base": -1, "new": 1},
                                                                  hypothesis="H")])
        plan["execution"]["experiment"] = dict(source_digest="A", parameters={"count": 1},
            directions=plan["directions"], changes={"p": dict(parameter="count", value=2)},
            modules={"new": ["p"]})
        first = lineage._current(plan, {})
        first["arms"][1].update(id="old", effect="neutral")
        plan["round"] = "R2"
        spec = dict(project="test", round="R2", history=[first], directions=plan["directions"],
                    needs={"base": "retest", "new": "retry"}, need="reduce error")
        workspace.write_json(self.root / "plan.tree.json", spec)
        with self.assertRaisesRegex(ValueError, "repeat_reason"):
            lineage.load(plan, self.root / "plan.json")
        plan["execution"]["experiment"]["source_digest"] = "B"
        self.assertEqual(len(lineage.load(plan, self.root / "plan.json")["rounds"]), 1)
        plan["execution"]["experiment"]["source_digest"] = "A"
        workspace.write_json(self.root / "plan.tree.json", dict(spec, repeat_reason="replication"))
        self.assertEqual(len(lineage.load(plan, self.root / "plan.json")["rounds"]), 1)
