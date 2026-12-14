"""Exercise the same git-ignored paths used in a checkout."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import workspace


class GoalIsolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name).resolve()
        self.git("init", "-q")
        (root / ".gitignore").write_text((workspace.CHECKOUT / ".gitignore").read_text())
        setting = patch.multiple(workspace, CHECKOUT=root, GOALS=root / "workspaces")
        setting.start()
        self.addCleanup(setting.stop)
        self.a = workspace.new_goal("first", "Improve score")
        self.b = workspace.new_goal("second", "Measure cost")
        self.request = self.a / "request.json"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args])

    def test_new_task_is_private_and_can_snapshot_its_own_code(self):
        self.assertEqual(json.loads(self.request.read_text())["objective"], "Improve score")
        with self.assertRaises(FileExistsError):
            workspace.new_goal("first", "Another goal")
        for name in ("../outside", ".", "", "a/b"):
            with self.assertRaises(ValueError):
                workspace.new_goal(name, "Goal")
        self.assertEqual(self.git("check-ignore", "workspaces/example/file"), b"workspaces/example/file\n")
        base = self.a / "base"
        (base / "input").write_text("data")
        (base / ".env.local").write_text("ignored")
        copy = self.a / "rounds" / "r01" / "source"
        workspace.copy_source(base, copy, copy.parent)
        self.assertEqual(list(workspace.fingerprint(copy)), ["input"])
        self.assertNotIn(b"workspaces", self.git("status", "--porcelain", "-uall"))
        self.assertEqual(workspace.lease_root(copy), workspace.lease_root(self.b / "rounds"))

    def test_cross_goal_paths_are_rejected(self):
        workspace.check_paths(self.request, self.a / "rounds/r01")
        (self.a / "link").symlink_to(self.b)
        for target in (self.a, self.b / "run", self.root / "visible", self.a / "link" / "out"):
            with self.assertRaises(ValueError):
                workspace.check_paths(self.request, target)
        for key in ("source", "measurement", "reproduction_notes"):
            with self.assertRaises(ValueError):
                workspace.check_inputs(self.request, {"research": {key: "../second/private"}})
        for src in ("link/base", "..", "../.."):
            with self.assertRaises(ValueError):
                workspace.check_inputs(self.request, {"execution": {"source": src}})
        with self.assertRaises(ValueError):
            workspace.check_paths(self.request, None, self.b / "tree.json")
