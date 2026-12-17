"""Validate the two optional skill links in an isolated home directory."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class SkillTest(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="radar skill ")
        self.addCleanup(sandbox.cleanup)
        self.home = Path(sandbox.name)
        self.installer = Path(__file__).resolve().parents[1] / "scripts" / "install-skill.sh"
        self.folders = [self.home / d / "skills" / "colab-radar" for d in (".agents", ".claude")]

    def call(self, *args):
        return subprocess.run(
            args,
            cwd=self.home,
            env={**os.environ, "HOME": str(self.home)},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def test_both_links_work_from_an_unrelated_directory(self):
        for _ in range(2):
            self.assertEqual(self.call(self.installer, "both").returncode, 0)
        for directory in self.folders:
            self.assertTrue(directory.is_symlink())
            self.assertTrue((directory / "SKILL.md").is_file())
            result = self.call(directory / "scripts/radar", "plan", "--tpu", "V6E1", "--json")
            self.assertEqual(result.returncode, 0)
            data = json.loads(result.stdout)
            self.assertEqual(data["targets"], ["V6E1"])
            self.assertFalse(data["creates_runtime"])

    def test_collision_is_rejected_before_installing_either_link(self):
        path = self.folders[1]
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text("keep me")
        self.assertEqual(self.call(self.installer, "both").returncode, 1)
        self.assertEqual((path / "SKILL.md").read_text(), "keep me")
        self.assertFalse(self.folders[0].exists())
