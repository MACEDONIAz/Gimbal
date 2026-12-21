import argparse
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import harness


class WorkspaceSkillTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_finds_skill_md_case_insensitively_and_ignores_common_dirs(self):
        (self.root / "SKILL.md").write_text("root skill", encoding="utf-8")
        (self.root / "skills" / "python").mkdir(parents=True)
        (self.root / "skills" / "python" / "skill.md").write_text("python skill", encoding="utf-8")
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "SKILL.md").write_text("ignored", encoding="utf-8")

        files = harness.find_skill_files(self.root)

        self.assertEqual(
            [path.as_posix() for path in files],
            ["SKILL.md", "skills/python/skill.md"],
        )

    def test_load_skills_formats_relative_paths_and_content(self):
        skill = self.root / "skills" / "testing"
        skill.mkdir(parents=True)
        (skill / "skill.md").write_text("# Testing\nUse focused tests.", encoding="utf-8")

        prompt = harness.load_skills(self.root)

        self.assertIn("## Workspace Skills", prompt)
        self.assertIn("Skill: skills/testing/skill.md", prompt)
        self.assertIn("# Testing\nUse focused tests.", prompt)

    def test_call_model_anthropic_includes_skills_in_system_prompt(self):
        (self.root / "SKILL.md").write_text("Always run tests.", encoding="utf-8")
        harness.ROOT = self.root
        harness.ARGS = argparse.Namespace(api="anthropic", model="test-model", max_tokens=100)
        harness.BASE = harness.APIS["anthropic"][0]
        harness.KEY = ""
        history = [{"role": "user", "content": "hello"}]

        response = {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}
        with patch.object(harness, "post", return_value=response) as post:
            text, calls = harness.call_model(history)

        body = post.call_args.args[0]
        self.assertEqual(text, "ok")
        self.assertEqual(calls, [])
        self.assertIn("Always run tests.", body["system"])


if __name__ == "__main__":
    unittest.main()
