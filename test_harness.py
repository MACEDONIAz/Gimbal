import argparse
import itertools
from io import BytesIO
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

    def test_lists_and_loads_only_the_selected_skill(self):
        skill = self.root / "skills" / "testing"
        skill.mkdir(parents=True)
        (skill / "skill.md").write_text("# Testing\nUse focused tests.", encoding="utf-8")
        (self.root / "SKILL.md").write_text("Do not load me implicitly.", encoding="utf-8")

        listed = harness.list_skills(self.root)
        selected = harness.load_skill("testing", self.root)

        self.assertEqual(listed[0], {"id": "1", "path": "SKILL.md", "name": "SKILL.md"})
        self.assertIn("Skill: skills/testing/skill.md", selected)
        self.assertIn("# Testing\nUse focused tests.", selected)
        self.assertNotIn("Do not load me implicitly.", selected)

    def test_parse_skill_prompt_requires_selection_and_task(self):
        self.assertEqual(harness.parse_skill_prompt("/skill 2 Add tests"), ("2", "Add tests"))
        self.assertEqual(
            harness.parse_skill_prompt("Please /skill 2 Add tests"),
            (None, "Please /skill 2 Add tests"),
        )
        with self.assertRaisesRegex(ValueError, "Use /skill"):
            harness.parse_skill_prompt("/skill")

    def test_composable_prompt_commands_apply_before_task(self):
        options, task = harness.parse_prompt_commands(
            "/skill testing /subagent /unlimited Make a test plan"
        )

        self.assertEqual(options, {
            "skill_selector": "testing",
            "allow_subagent": True,
            "unlimited": True,
        })
        self.assertEqual(task, "Make a test plan")

    def test_composable_prompt_commands_can_be_ordered_and_leave_task_slashes_alone(self):
        options, task = harness.parse_prompt_commands(
            "/unlimited /subagent /skill files inspect /src"
        )

        self.assertEqual(options, {
            "skill_selector": "files",
            "allow_subagent": True,
            "unlimited": True,
        })
        self.assertEqual(task, "inspect /src")

    def test_composable_prompt_commands_validate_skill_and_task(self):
        with self.assertRaisesRegex(ValueError, "Use /skill"):
            harness.parse_prompt_commands("/skill testing")
        with self.assertRaisesRegex(ValueError, "followed by a task"):
            harness.parse_prompt_commands("/subagent /unlimited")

    def test_unlimited_step_range_ignores_configured_limit(self):
        with patch.object(harness, "MAX_STEPS", 1):
            self.assertIsNone(harness.step_limit_error(unlimited=True))
            self.assertEqual(list(itertools.islice(harness.step_range(unlimited=True), 3)), [0, 1, 2])

    def test_call_model_does_not_include_workspace_skills_implicitly(self):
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
        self.assertNotIn("Always run tests.", body["system"])
        self.assertNotIn("subagent", [tool["name"] for tool in body["tools"]])

    def test_call_model_includes_explicitly_selected_skill(self):
        (self.root / "skills" / "testing").mkdir(parents=True)
        (self.root / "skills" / "testing" / "SKILL.md").write_text("Use focused tests.", encoding="utf-8")
        harness.ROOT = self.root
        harness.ARGS = argparse.Namespace(api="anthropic", model="test-model", max_tokens=100)
        harness.BASE = harness.APIS["anthropic"][0]
        harness.KEY = ""

        with patch.object(
            harness, "post",
            return_value={"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"},
        ) as post:
            harness.call_model(
                [], system_prompt=harness.get_system_prompt(self.root, "testing")
            )

        self.assertIn("Use focused tests.", post.call_args.args[0]["system"])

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

    def test_call_model_gemini_uses_function_declarations_and_response_parts(self):
        harness.ROOT = self.root
        harness.ARGS = argparse.Namespace(api="gemini", model="gemini-test", max_tokens=100)
        harness.BASE = harness.APIS["gemini"][0]
        harness.KEY = "test-key"
        response = {"candidates": [{"content": {"role": "model", "parts": [
            {"text": "Checking."},
            {"functionCall": {"id": "call-1", "name": "read_file", "args": {"path": "note.txt"}}},
        ]}}]}

        with patch.object(harness, "post", return_value=response) as post:
            text, calls = harness.call_model([harness.user_msg("read note.txt")])

        body = post.call_args.args[0]
        self.assertEqual(body["contents"], [{"role": "user", "parts": [{"text": "read note.txt"}]}])
        self.assertEqual(body["tools"][0]["functionDeclarations"][0]["name"], "list_files")
        self.assertEqual((text, calls), ("Checking.", [("call-1", "read_file", {"path": "note.txt"})]))

    def test_gemini_tool_results_are_returned_as_function_responses(self):
        history = [{"role": "model", "parts": [
            {"functionCall": {"id": "call-1", "name": "read_file", "args": {"path": "note.txt"}}}
        ]}]
        harness.ARGS = argparse.Namespace(api="gemini")

        harness.add_results(history, [("call-1", "read_file", "file contents", False)])

        self.assertEqual(history[-1], {"role": "user", "parts": [
            {"functionResponse": {
                "id": "call-1", "name": "read_file", "response": {"result": "file contents"}
            }}
        ]})

    def test_gemini_post_uses_model_endpoint_and_api_key_header(self):
        harness.ARGS = argparse.Namespace(api="gemini", model="models/gemini-test")
        harness.BASE = harness.APIS["gemini"][0]
        harness.KEY = "test-key"

        with patch.object(harness.urllib.request, "build_opener") as build_opener:
            build_opener.return_value.open.return_value = BytesIO(b"{}")
            harness.post({})

        request = build_opener.return_value.open.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent",
        )
        self.assertEqual(request.headers["X-goog-api-key"], "test-key")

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
