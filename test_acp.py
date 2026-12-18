import unittest

import acp


class ACPPromptResponseTests(unittest.TestCase):
    def test_unknown_session_returns_json_rpc_error(self):
        server = acp.ACPServer()
        responses = []
        server.respond = lambda request_id, result=None, error=None: responses.append(
            (request_id, result, error)
        )

        server.run_prompt("missing-session", "hello", 42)

        self.assertEqual(
            responses,
            [(
                42,
                None,
                {"code": -32002, "message": "Unknown session"},
            )],
        )

    def test_invalid_prompt_returns_json_rpc_error(self):
        server = acp.ACPServer()
        session_id = "session"
        server.sessions[session_id] = {
            "id": session_id,
            "cwd": ".",
            "history": [],
            "cancelled": False,
        }
        responses = []
        server.respond = lambda request_id, result=None, error=None: responses.append(
            (request_id, result, error)
        )

        server.run_prompt(session_id, 123, 42)

        self.assertEqual(
            responses,
            [(
                42,
                None,
                {"code": -32602, "message": "prompt must be a string or an array"},
            )],
        )


if __name__ == "__main__":
    unittest.main()
