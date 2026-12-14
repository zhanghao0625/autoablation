import copy
import json
import unittest
from pathlib import Path

from autoablation.analysis import analyze, render_report
from autoablation.design import generate, review


def round18():
    path = Path(__file__).resolve().parents[1] / "examples/vbot_recovery/round18/plan.json"
    return json.loads(path.read_text(encoding="utf-8"))


class DesignTests(unittest.TestCase):
    def setUp(self):
        self.plan = round18()

    def test_review(self):
        self.assertTrue(review(self.plan)["ok"])
        self.plan["train_seeds"] = [3]
        self.assertTrue(review(self.plan)["warnings"])
        self.plan["train_seeds"] = [3, 3]
        self.assertFalse(review(self.plan)["ok"])

    def test_identification(self):
        for i, weights in [
            (0, {"16d": -1, "18c": 1}),                # changes two factors
            (1, {"16d": -1, "18a": 2}),                # doesn't sum to zero
            (2, {"18a": -1, "18x": 1}),                # unknown arm
            (3, {"16d": 1, "18a": 1, "18b": -1, "18c": -1}),  # main effect
            (3, {"16d": 1, "18a": -1, "18b": -1, "18d": 1}),  # third level
        ]:
            with self.subTest(weights=weights):
                plan = copy.deepcopy(self.plan)
                plan["contrasts"][i]["weights"] = weights
                self.assertFalse(review(plan)["ok"])

    def test_invalid_plan(self):
        for field, value in [("train_seeds", [True]), ("contrasts", [0]), ("variants", {}),
                             ("hypotheses", []), ("evaluation", {"primary": [[1]]}),
                             ("evaluation", {"primary": ["score"], "trials_per_seed": 10}),
                             ("evaluation", {**self.plan["evaluation"], "trials_per_seed": False}),
                             ("training", {"iterations": 0}), ("resources", {"max_runs": 11})]:
            with self.subTest(field=field):
                self.assertFalse(review({**self.plan, field: value})["ok"])
        self.plan["variants"]["18b"]["iterations"] = 60000
        self.assertFalse(review(self.plan)["ok"])

    def test_grid(self):
        factors = {"progress_weight": [1, 0.5, 0.5, 0], "extra_smoothing_ms": [[100, 200]]}
        self.plan["factor_hypotheses"] = {"progress_weight": "H1", "extra_smoothing_ms": "H2"}
        orig = copy.deepcopy(self.plan)
        plan = generate(self.plan, factors)
        self.assertEqual(self.plan, orig)
        self.assertTrue(review(plan)["ok"])
        self.assertTrue(plan["example_only"])
        self.assertEqual(plan["variants"]["16d"], self.plan["variants"]["16d"])
        self.assertEqual(len(plan["variants"]), 6)
        self.assertEqual(sum(c["kind"] == "interaction" for c in plan["contrasts"]), 2)
        self.assertEqual(plan["hypotheses"], self.plan["hypotheses"])
        self.plan["resources"]["max_runs"] = 14
        with self.assertRaises(ValueError):
            generate(self.plan, factors)

    def test_generated_hypothesis_review(self):
        plan = generate(self.plan, {"progress_weight": [0.5]})
        self.assertTrue(review(plan)["warnings"])
        self.plan["factor_hypotheses"] = {"progress_weight": "H3"}
        with self.assertRaises(ValueError):
            generate(self.plan, {"progress_weight": [0.5]})

    def test_bad_factors(self):
        for factors in [{}, {"oops": [0]}, {"source": ["train"]}, {"progress_weight": [1]}]:
            with self.subTest(factors=factors), self.assertRaises(ValueError):
                generate(self.plan, factors)


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.plan = round18()
        self.plan["evaluation"].update(primary=["value"], checks=["rate_pct"], descriptive=[])
        # A large shared seed effect cancels only with paired differences.
        effects = {"16d": 0, "18a": 1, "18b": -2, "18c": 2, "18d": 4}
        self.rows = [
            dict(variant=v, seed=str(s), value=str(100 * s + effect * s), rate_pct=95)
            for v, effect in effects.items() for s in [2, 0, 1]
        ]

    def test_paired_statistics(self):
        result = analyze(self.plan, list(reversed(self.rows)))
        self.assertTrue(result["complete"])
        self.assertEqual(result["observed"], 15)
        self.assertEqual(result["groups"]["18a"]["value"]["sd"], 101)
        self.assertEqual(result["contrasts"][0]["metrics"]["value"]["sd"], 1)
        interaction = result["contrasts"][3]["metrics"]["value"]
        self.assertEqual(interaction, {"mean": 3, "sd": 3, "n": 3, "by_seed": {"0": 0, "1": 3, "2": 6}})
        text = render_report(self.plan, result)
        self.assertIn("15/15", text)
        self.assertIn("样本标准差", text)
        self.assertIn("18c + 16d − 18a − 18b", text)

    def test_no_partial_conclusions(self):
        invalid = [
            {"rate_pct": 101}, {"rate_pct": float("inf")}, {"rate_pct": None},
            {"value": "nan"}, {"value": True}, {"value": ""},
            {"seed": 5}, {"seed": False}, {"variant": "unknown"},
        ]
        for rows in [[], self.rows[1:], self.rows + self.rows[:1]] + [
            [{**self.rows[0], **fields}] + self.rows[1:] for fields in invalid
        ]:
            result = analyze(self.plan, rows)
            self.assertFalse(result["complete"])
            self.assertTrue(result["errors"])
            self.assertEqual(result["contrasts"], [])
            self.assertEqual(result["groups"], {})
            self.assertIn("暂缓比较", render_report(self.plan, result))

    def test_one_seed_and_markdown(self):
        self.plan["train_seeds"] = [0]
        self.plan["objective"] = "<script>alert(1)</script>"
        result = analyze(self.plan, [r for r in self.rows if r["seed"] == "0"])
        self.assertTrue(result["complete"])
        self.assertIsNone(result["groups"]["18a"]["value"]["sd"])
        self.assertNotIn("<script>", render_report(self.plan, result))
        json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
