import copy
import json
import unittest
from pathlib import Path

from src.analysis import analyze, render_report
from src.design import generate, review


def sample_plan():
    path = Path(__file__).resolve().parent / "fixture/plan.json"
    return json.loads(path.read_text(encoding="utf-8"))


class DesignTests(unittest.TestCase):
    def setUp(self):
        self.plan = sample_plan()
        for config in self.plan["variants"].values():
            config["penalty"] = 1

    def test_review(self):
        self.assertTrue(review(self.plan)["ok"])
        self.plan["train_seeds"] = [3]
        self.assertTrue(review(self.plan)["warnings"])
        self.plan["train_seeds"] = [3, 3]
        self.assertFalse(review(self.plan)["ok"])

    def test_experiment_types_are_per_candidate_and_separate_from_contrasts(self):
        types = {"quad": "sensitivity", "sine": "ablation", "both": "ablation"}
        plan = {**self.plan, "experiment_types": types}
        self.assertTrue(review(plan)["ok"])
        self.assertEqual(analyze(plan, [])["experiment_types"], types)
        report = render_report(plan, analyze(plan, []))
        for label in ("消融实验 Ablation", "参数实验 Sensitivity"):
            self.assertIn(label, report)
        self.assertIn("暂缓比较", report)
        for bad in (None, "ablation", {}, {**types, "linear": "sensitivity"}, {**types, "extra": "ablation"},
                    {**types, "sine": "exploration"}, {**types, "both": "validation"},
                    {**types, "sine": "add_one"}, {**types, "both": ["sensitivity", "ablation"]}):
            with self.subTest(bad=bad):
                self.assertFalse(review({**plan, "experiment_types": bad})["ok"])
        for config in self.plan["variants"].values():
            config["experiment_type"] = "ablation"
        self.assertFalse(review(self.plan)["ok"])

    def test_new_grid_replaces_intent_without_changing_factor_design(self):
        self.plan["experiment_types"] = {"old": "ablation"}
        factors = {"penalty": [0.5, 0.0]}
        grid = generate(self.plan, factors)
        self.assertEqual(grid["experiment_types"], {"v001": "sensitivity", "v002": "sensitivity"})
        other = generate(self.plan, factors, experiment_type="ablation")
        self.assertEqual(other["experiment_types"], {"v001": "ablation", "v002": "ablation"})
        self.assertEqual(grid["variants"], other["variants"])
        self.assertEqual(grid["contrasts"], other["contrasts"])
        self.assertEqual(self.plan["experiment_types"], {"old": "ablation"})
        mixed = generate(self.plan, {"penalty": [0.5], "sine": [True]})
        self.assertEqual(mixed["experiment_types"],
                         {"v001": "ablation", "v002": "sensitivity", "v003": "ablation"})
        with self.assertRaises(ValueError):
            generate(self.plan, factors, experiment_type="interaction")

    def test_identification(self):
        for i, weights in [
            (0, {"linear": -1, "both": 1}),                # changes two factors
            (1, {"linear": -1, "quad": 2}),                # doesn't sum to zero
            (1, {"quad": -1, "unknown": 1}),                # unknown arm
            (2, {"linear": 1, "quad": 1, "sine": -1, "both": -1}),  # main effect
        ]:
            with self.subTest(weights=weights):
                plan = copy.deepcopy(self.plan)
                plan["contrasts"][i]["weights"] = weights
                self.assertFalse(review(plan)["ok"])

        self.plan["variants"]["both"]["sine"] = 2  # Third level breaks the 2 × 2 design.
        self.assertFalse(review(self.plan)["ok"])

    def test_invalid_plan(self):
        for field, value in [("train_seeds", [True]), ("contrasts", [0]), ("variants", {}),
                             ("hypotheses", []), ("evaluation", {"primary": [[1]]}),
                             ("evaluation", {"primary": ["score"], "trials_per_seed": 10}),
                             ("evaluation", {**self.plan["evaluation"], "trials_per_seed": False}),
                             ("training", {"iterations": 0}), ("resources", {"max_runs": 11})]:
            with self.subTest(field=field):
                self.assertFalse(review({**self.plan, field: value})["ok"])
        self.plan["variants"]["sine"]["iterations"] = 500
        self.assertFalse(review(self.plan)["ok"])

    def test_grid(self):
        factors = {"penalty": [1, 0.5, 0.5, 0], "sine": [True]}
        self.plan["factor_hypotheses"] = {"penalty": "H1", "sine": "H2"}
        orig = copy.deepcopy(self.plan)
        plan = generate(self.plan, factors)
        self.assertEqual(self.plan, orig)
        self.assertTrue(review(plan)["ok"])
        self.assertEqual(plan.get("example_only"), self.plan.get("example_only"))
        self.assertEqual(plan["variants"]["linear"], self.plan["variants"]["linear"])
        self.assertEqual(len(plan["variants"]), 6)
        self.assertEqual(sum(c["kind"] == "interaction" for c in plan["contrasts"]), 2)
        self.assertEqual(plan["hypotheses"], self.plan["hypotheses"])
        self.plan["resources"]["max_runs"] = 14
        with self.assertRaises(ValueError):
            generate(self.plan, factors)

    def test_generated_hypothesis_review(self):
        plan = generate(self.plan, {"penalty": [0.5]})
        self.assertTrue(review(plan)["warnings"])
        self.plan["factor_hypotheses"] = {"penalty": "H3"}
        with self.assertRaises(ValueError):
            generate(self.plan, {"penalty": [0.5]})

    def test_bad_factors(self):
        for factors in [{}, {"oops": [0]}, {"source": ["train"]}, {"penalty": [1]}]:
            with self.subTest(factors=factors), self.assertRaises(ValueError):
                generate(self.plan, factors)


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.plan = sample_plan()
        self.plan["evaluation"].update(primary=["value"], checks=["rate_pct"], descriptive=[])
        # A large shared seed effect cancels only with paired differences.
        effects = {"linear": 0, "quad": 1, "sine": -2, "both": 2}
        self.rows = [
            dict(variant=v, seed=str(s), value=str(100 * s + effect * s), rate_pct=95)
            for v, effect in effects.items() for s in [2, 0, 1]
        ]

    def test_paired_statistics(self):
        result = analyze(self.plan, list(reversed(self.rows)))
        self.assertTrue(result["complete"])
        self.assertEqual(result["observed"], 12)
        self.assertEqual(result["groups"]["quad"]["value"]["sd"], 101)
        self.assertEqual(result["contrasts"][0]["metrics"]["value"]["sd"], 1)
        interaction = result["contrasts"][2]["metrics"]["value"]
        self.assertEqual(interaction, {"mean": 3, "sd": 3, "n": 3, "by_seed": {"0": 0, "1": 3, "2": 6}})
        text = render_report(self.plan, result)
        self.assertIn("12/12", text)
        self.assertIn("样本标准差", text)
        self.assertIn("both + linear − quad − sine", text)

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
        self.assertIsNone(result["groups"]["quad"]["value"]["sd"])
        self.assertNotIn("<script>", render_report(self.plan, result))
        json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
