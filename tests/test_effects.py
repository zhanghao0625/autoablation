import unittest

from autoablation.effects import assess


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
        self.assertEqual(self.result()["deltas"], {"error": 1})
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

    def robot(self):
        self.plan.update(adapter="partymimic", evaluation={
            "primary": ["ratio", "stall_pct", "rush_pct"], "checks": ["success_pct"],
            "recovery_target_5s_pct": 99,
        })
        self.directions = {"ratio": "one", "stall_pct": "min", "rush_pct": "min", "success_pct": "max"}
        self.groups["arm"]["success_pct"] = metric(99, 100)
        self.groups["base"]["success_pct"] = metric(97, 99)
        # The baseline mean is 1 already. Each seed gets closer to 1 in the new arm.
        self.state["continuity"] = [
            dict(pair="arm", variant=v, seed=i, valid=10 + i, ratio=x, stall_pct=5, rush_pct=6)
            for v, values in [("base", [0.5, 1.5]), ("arm", [1.25, 1.25])]
            for i, x in enumerate(values)
        ] + [dict(pair="arm", seed="pooled"), dict(pair="other", variant="base", seed=0)]

    def test_compare_distance_per_seed_and_keep_raw_deltas(self):
        self.robot()
        self.assertEqual(self.result()["effect"], "better")
        self.assertEqual(self.result()["deltas"]["ratio"], 0.25)
        self.groups["arm"]["success_pct"] = metric(98, 99)
        self.assertEqual(self.result()["effect"], "mixed")
        self.assertIn("99%", self.result()["evidence"])
        del self.directions["success_pct"]
        self.assertEqual(self.result()["effect"], "neutral")

    def test_invalid_pairs(self):
        for change in [{"valid": 0}, {"valid": 9}, {"pair": "other"}, {"seed": "pooled"},
                       {"ratio": None}, {"stall_pct": 101}, {"seed": 1}]:
            self.robot()
            self.state["continuity"][0].update(change)
            self.assertEqual(self.result()["effect"], "pending")
        self.robot()
        self.state["continuity"].append(self.state["continuity"][0])
        self.assertEqual(self.result()["effect"], "pending")
