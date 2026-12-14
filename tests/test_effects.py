import unittest

from src.effects import assess


def metric(*values):
    return {"by_seed": {str(i): value for i, value in enumerate(values)}}


class EffectTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"baseline": "base", "train_seeds": [0, 1],
                     "evaluation": {"primary": ["error"], "checks": ["score"],
                                    "descriptive": ["duration"]}}
        self.state = {"verified": True, "complete": True}
        self.groups = {
            "base": {"error": metric(3, 4), "score": metric(5, 6), "duration": metric(2, 2)},
            "arm": {"error": metric(2, 1), "score": metric(6, 7), "duration": metric(9, 9)},
        }
        self.summary = {"complete": True, "groups": self.groups}
        self.directions = {"error": "min", "score": "max", "duration": "min"}

    def result(self, arm="arm"):
        return assess(self.plan, self.state, self.summary, arm, self.directions)

    def test_directions_and_tradeoff(self):
        self.assertEqual(self.result("base")["effect"], "neutral")
        self.assertEqual(self.result()["effect"], "better")
        self.assertEqual(self.result()["deltas"], {"error": -2, "score": 1})
        self.groups["arm"]["score"] = metric(0, 0)
        self.assertEqual(self.result()["effect"], "mixed")
        self.groups["arm"]["error"] = metric(4, 5)
        self.assertEqual(self.result()["effect"], "worse")
        del self.directions["score"]
        self.assertEqual(self.result()["effect"], "neutral")
        del self.directions["error"]
        self.assertEqual(self.result()["effect"], "neutral")

    def test_pending_on_unverified_or_incomplete_data(self):
        for data, field in [(self.state, "complete"), (self.state, "verified"), (self.summary, "complete")]:
            data[field] = False
            self.assertEqual(self.result()["effect"], "pending")
            data[field] = True
        for values in [(2,), (2, 3, 4), (2, float("nan")), (True, 3)]:
            self.groups["arm"]["error"] = metric(*values)
            self.assertEqual(self.result()["effect"], "pending")
            self.assertFalse(self.result()["deltas"])

    def test_direction_per_seed_and_absolute_limits(self):
        self.groups["base"]["error"] = metric(.5, 1.5)
        self.groups["arm"]["error"] = metric(1.25, 1.25)
        self.directions["error"] = "one"
        self.assertEqual(self.result()["effect"], "better")
        self.assertEqual(self.result()["deltas"]["error"], .25)
        self.plan["evaluation"]["policy"] = {"score": {"floor": 7}}
        self.assertEqual(self.result()["effect"], "mixed")

    def test_noise_margin_constraint_and_tiny_gain(self):
        self.groups["arm"]["error"] = metric(3-1e-10, 4-1e-10)
        self.assertEqual(self.result()["effect"], "neutral")
        self.groups["arm"]["error"] = metric(2, 5)
        self.assertEqual(self.result()["effect"], "neutral")
        self.groups["arm"]["score"] = metric(4.9, 5.9)
        self.assertEqual(self.result()["effect"], "worse")
        self.groups["arm"]["error"] = metric(2, 3)
        self.plan["evaluation"]["policy"] = {"score": {"tolerance": .2}, "error": {"min_gain": 1.1}}
        self.assertEqual(self.result()["effect"], "neutral")
        self.plan["evaluation"]["policy"]["error"]["min_gain"] = 1
        self.assertEqual(self.result()["effect"], "better")
        self.groups["arm"]["error"] = metric(0, 4.1)
        self.assertEqual(self.result()["effect"], "neutral")

    def test_holdout_must_reproduce_the_declared_metric(self):
        self.plan["evaluation"].update(primary=["error", "score"], checks=[])
        self.plan["execution"] = {"experiment": {"targets": {"arm": "error"}}}
        self.assertEqual(self.result()["effect"], "better")
        self.groups["arm"]["error"] = self.groups["base"]["error"]
        self.assertEqual(self.result()["effect"], "neutral")
