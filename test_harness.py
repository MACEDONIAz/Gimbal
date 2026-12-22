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
        self.assertNotIn("subagent", [tool["name"] for tool in body["tools"]])

    def test_subagent_prefix_is_only_recognized_at_prompt_start(self):
        self.assertEqual(harness.parse_subagent_prompt("/subagent inspect this"), (True, "inspect this"))
        self.assertEqual(harness.parse_subagent_prompt("/subagent"), (True, ""))
        self.assertEqual(harness.parse_subagent_prompt("/subagents do this"), (False, "/subagents do this"))
        self.assertEqual(harness.parse_subagent_prompt("Please /subagent do this"), (False, "Please /subagent do this"))

    def test_call_model_exposes_subagent_only_for_opted_in_turns(self):
        harness.ROOT = self.root
        harness.ARGS = argparse.Namespace(api="anthropic", model="test-model", max_tokens=100)
        harness.BASE = harness.APIS["anthropic"][0]
        harness.KEY = ""
        response = {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}

        with patch.object(harness, "post", return_value=response) as post:
            harness.call_model([], allow_subagent=True)

        body = post.call_args.args[0]
        subagent = next(tool for tool in body["tools"] if tool["name"] == "subagent")
        self.assertEqual(subagent["input_schema"]["required"], ["task"])
        self.assertIn("subagent tool is available", body["system"])

    def test_call_model_exposes_subagent_for_all_supported_apis(self):
        responses = {
            "responses": {"status": "completed", "output": []},
            "chat": {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]},
        }
        harness.ROOT = self.root
        harness.KEY = ""
        for api, response in responses.items():
            with self.subTest(api=api):
                harness.ARGS = argparse.Namespace(api=api, model="test-model", max_tokens=100)
                harness.BASE = harness.APIS[api][0]
                with patch.object(harness, "post", return_value=response) as post:
                    harness.call_model([], allow_subagent=True)
                body = post.call_args.args[0]
                names = (
                    [tool["name"] for tool in body["tools"]]
                    if api == "responses"
                    else [tool["function"]["name"] for tool in body["tools"]]
                )
                self.assertIn("subagent", names)
                self.assertIn("subagent tool is available", body.get("instructions", body.get("messages", [{}])[0].get("content", "")))

    def test_subagent_uses_isolated_history_and_cannot_delegate(self):
        (self.root / "note.txt").write_text("subagent fixture", encoding="utf-8")
        harness.ROOT = self.root
        harness.ARGS = argparse.Namespace(api="anthropic", model="test-model", max_tokens=100)
        harness.BASE = harness.APIS["anthropic"][0]
        harness.KEY = ""
        responses = [
            {"content": [{"type": "tool_use", "id": "tool-1", "name": "read_file",
                          "input": {"path": "note.txt"}}], "stop_reason": "tool_use"},
            {"content": [{"type": "text", "text": "The file contains the fixture text."}],
             "stop_reason": "end_turn"},
        ]

        with patch.object(harness, "post", side_effect=responses) as post:
            result = harness.run_subagent({"task": "Read note.txt and report its contents."})

        self.assertIn("The file contains the fixture text.", result)
        first_tools = post.call_args_list[0].args[0]["tools"]
        self.assertNotIn("subagent", [tool["name"] for tool in first_tools])
        tool_results = [
            block
            for message in post.call_args_list[1].args[0]["messages"]
            for block in (message.get("content") if isinstance(message.get("content"), list) else [])
            if block.get("type") == "tool_result"
        ]
        self.assertEqual(tool_results[0]["content"], "subagent fixture")


if __name__ == "__main__":
    unittest.main()
