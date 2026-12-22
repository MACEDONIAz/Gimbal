#!/usr/bin/env python3
"""Agent Client Protocol (ACP) adapter for Gimbal.

This module speaks newline-delimited JSON-RPC 2.0 on stdin/stdout.  It is
intentionally separate from harness.py so the CLI and web UI keep their existing
behaviour.
"""

import json
import secrets
import sys
import threading
import traceback
import uuid
from pathlib import Path

import harness


class ACPError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ACPServer:
    def __init__(self, stdin=None, stdout=None, err=None):
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.err = err or sys.stderr
        self.lock = threading.Lock()
        self.pending = {}
        self.pending_lock = threading.Lock()
        self.sessions = {}
        self.sessions_lock = threading.Lock()
        self.running = True

    def send(self, message):
        line = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        with self.lock:
            self.stdout.write(line + "\n")
            self.stdout.flush()

    def respond(self, request_id, result=None, error=None):
        response = {"jsonrpc": "2.0", "id": request_id}
        if error is not None:
            response["error"] = error
        else:
            response["result"] = result
        self.send(response)

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method, params, timeout=600):
        request_id = secrets.token_hex(12)
        event = threading.Event()
        record = {"event": event, "response": None}
        with self.pending_lock:
            self.pending[request_id] = record
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        if not event.wait(timeout):
            with self.pending_lock:
                self.pending.pop(request_id, None)
            raise ACPError(-32000, "The ACP client did not answer the request")
        return record["response"]

    def session_update(self, session_id, update):
        self.notify("session/update", {"sessionId": session_id, "update": update})

    def get_session(self, session_id):
        with self.sessions_lock:
            session = self.sessions.get(session_id)
        if session is None:
            raise ACPError(-32002, "Unknown session")
        return session

    def initialize(self, params):
        protocol_version = params.get("protocolVersion", 1)
        return {
            "protocolVersion": protocol_version,
            "agentInfo": {"name": "Gimbal", "title": "Gimbal", "version": "1.0"},
            "agentCapabilities": {
                "loadSession": True,
                "promptCapabilities": {
                    "image": False,
                    "audio": False,
                    "embeddedContext": True,
                },
            },
        }

    def new_session(self, params):
        if not hasattr(harness, "ROOT"):
            harness.ROOT = Path.cwd().resolve()
        if not hasattr(harness, "ARGS"):
            harness.ARGS = type("Args", (), {
                "api": "anthropic",
                "model": "claude-sonnet-5-5",
                "max_tokens": 8192,
            })()
            harness.BASE = harness.APIS["anthropic"][0]
            harness.KEY = ""
        cwd = params.get("cwd")
        if cwd:
            root = Path(cwd).expanduser().resolve()
        else:
            root = harness.ROOT
        if not root.is_dir():
            raise ACPError(-32602, "cwd must be an existing directory")

        session_id = str(uuid.uuid4())
        with harness.lock:
            old_root = harness.ROOT
            harness.ROOT = root
        session = {
            "id": session_id,
            "cwd": str(root),
            "history": [],
            "cancelled": False,
        }
        with self.sessions_lock:
            self.sessions[session_id] = session
        return {
            "sessionId": session_id,
            "modes": {
                "currentModeId": "default",
                "availableModes": [{"id": "default", "name": "Default", "description": "Normal agent mode"}],
            },
        }

    def load_session(self, params):
        session_id = params.get("sessionId")
        session = self.get_session(session_id)
        harness.ROOT = Path(session["cwd"]).resolve()
        return {}

    def prompt_text(self, prompt):
        if isinstance(prompt, str):
            return prompt
        if not isinstance(prompt, list):
            raise ACPError(-32602, "prompt must be a string or an array")

        parts = []
        for block in prompt:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                parts.append(block.get("text", ""))
            elif kind == "resource":
                resource = block.get("resource") or {}
                text = resource.get("text")
                if text is not None:
                    parts.append(text)
            elif kind == "resource_link":
                uri = block.get("uri")
                if uri:
                    parts.append(uri)
        return "\n".join(part for part in parts if part)

    def approve(self, session, tool_call_id, title, raw_input, locations=None):
        options = [
            {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
            {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
        ]
        tool_call = {
            "toolCallId": tool_call_id,
            "title": title,
            "kind": "execute",
            "status": "pending",
            "rawInput": raw_input,
        }
        if locations:
            tool_call["locations"] = locations
        try:
            response = self.request(
                "session/request_permission",
                {"sessionId": session["id"], "toolCall": tool_call, "options": options},
            )
        except ACPError:
            return False
        if isinstance(response, dict):
            outcome = response.get("outcome") or {}
            if outcome.get("outcome") == "selected":
                return outcome.get("optionId") == "allow_once"
            if outcome.get("outcome") == "cancelled":
                return False
        return False

    def run_prompt(self, session_id, prompt, request_id):
        try:
            self._run_prompt(session_id, prompt, request_id)
        except ACPError as exc:
            error = {"code": exc.code, "message": exc.message}
            if exc.data is not None:
                error["data"] = exc.data
            self.respond(request_id, error=error)
        except Exception as exc:
            self.respond(request_id, error={
                "code": -32603,
                "message": "Internal error",
                "data": str(exc),
            })

    def _run_prompt(self, session_id, prompt, request_id):
        session = self.get_session(session_id)
        if session["cancelled"]:
            self.respond(request_id, {"stopReason": "cancelled"})
            return

        text = self.prompt_text(prompt)
        if not text:
            self.respond(request_id, {"stopReason": "cancelled"})
            return

        try:
            options, text = harness.parse_prompt_commands(text)
        except ValueError as exc:
            raise ACPError(-32602, str(exc)) from exc
        if not text:
            raise ACPError(-32602, "A prompt command must be followed by a task")
        allow_subagent = options["allow_subagent"]
        skill_selector = options["skill_selector"]

        harness.ROOT = Path(session["cwd"]).resolve()
        session["cancelled"] = False
        session["history"].append(harness.user_msg(text))
        original_approve = harness.approve

        def approval(path, diff):
            tool_call_id = "gimbal-" + secrets.token_hex(8)
            self.session_update(session_id, {
                "sessionUpdate": "tool_call",
                "toolCallId": tool_call_id,
                "title": "Change " + path,
                "kind": "edit",
                "status": "pending",
                "rawInput": {"path": path, "diff": diff},
            })
            return self.approve(session, tool_call_id, "Change " + path,
                                {"path": path, "diff": diff})

        harness.approve = approval
        stop_reason = "end_turn"
        try:
            for _ in harness.step_range(options["unlimited"]):
                if session["cancelled"]:
                    stop_reason = "cancelled"
                    break
                reply, calls = harness.call_model(
                    session["history"], allow_subagent=allow_subagent,
                    system_prompt=harness.get_system_prompt(harness.ROOT, skill_selector),
                )
                if session["cancelled"]:
                    stop_reason = "cancelled"
                    break
                if reply:
                    self.session_update(session_id, {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": reply},
                    })
                if not calls:
                    break

                results = []
                for call_id, name, args in calls:
                    if isinstance(args, str):
                        args = json.loads(args)
                    tool_call_id = "gimbal-" + secrets.token_hex(8)
                    title = harness.tool_label(name, args) if hasattr(harness, "tool_label") else name
                    locations = [{"path": args["path"]}] if isinstance(args, dict) and args.get("path") else None
                    self.session_update(session_id, {
                        "sessionUpdate": "tool_call",
                        "toolCallId": tool_call_id,
                        "title": title,
                        "kind": "execute",
                        "status": "pending",
                        "rawInput": args,
                        "locations": locations,
                    })
                    try:
                        out = harness.run_tool(
                            name, args, allow_subagent=allow_subagent, skill_selector=skill_selector,
                            unlimited=options["unlimited"],
                        )
                        bad = False
                        status = "completed"
                    except Exception as exc:
                        out = "Error: " + str(exc)
                        bad = True
                        status = "failed"
                    results.append((call_id, name, out, bad))
                    self.session_update(session_id, {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": tool_call_id,
                        "status": status,
                        "rawOutput": {"output": out},
                    })
                    if session["cancelled"]:
                        stop_reason = "cancelled"
                        break
                if stop_reason == "cancelled":
                    break
                harness.add_results(session["history"], results)
            else:
                if not options["unlimited"] and harness.MAX_STEPS is not None:
                    message = f"Reached the {harness.MAX_STEPS}-step limit."
                    self.session_update(session_id, {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Error: " + message},
                    })
                    stop_reason = "max_tokens"
        except Exception as exc:
            self.session_update(session_id, {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Error: " + str(exc)},
            })
            stop_reason = "end_turn"
        finally:
            harness.approve = original_approve

        self.respond(request_id, {"stopReason": stop_reason})

    def cancel(self, params):
        session_id = params.get("sessionId")
        session = self.get_session(session_id)
        session["cancelled"] = True
        return {}

    def dispatch(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return
        method = message.get("method")
        request_id = message.get("id")

        if "method" not in message:
            if request_id is not None:
                with self.pending_lock:
                    record = self.pending.pop(request_id, None)
                if record is not None:
                    record["response"] = message.get("result")
                    if "error" in message:
                        record["response"] = {"error": message["error"]}
                    record["event"].set()
            return

        params = message.get("params") or {}
        try:
            if method == "initialize":
                result = self.initialize(params)
            elif method in ("session/new", "session/create"):
                result = self.new_session(params)
            elif method == "session/load":
                result = self.load_session(params)
            elif method == "session/prompt":
                if request_id is None:
                    raise ACPError(-32600, "session/prompt must be a request")
                session_id = params.get("sessionId")
                if not session_id:
                    raise ACPError(-32602, "sessionId is required")
                threading.Thread(
                    target=self.run_prompt,
                    args=(session_id, params.get("prompt"), request_id),
                    daemon=True,
                ).start()
                return
            elif method == "session/cancel":
                result = self.cancel(params)
            elif method in ("shutdown", "exit"):
                self.running = False
                result = {}
            else:
                raise ACPError(-32601, "Method not found: " + str(method))
            if request_id is not None:
                self.respond(request_id, result)
        except ACPError as exc:
            if request_id is not None:
                error = {"code": exc.code, "message": exc.message}
                if exc.data is not None:
                    error["data"] = exc.data
                self.respond(request_id, error={"code": exc.code, "message": exc.message,
                                               "data": exc.data} if exc.data is not None else
                               {"code": exc.code, "message": exc.message})
        except Exception as exc:
            if request_id is not None:
                self.respond(request_id, error={"code": -32603,
                                                 "message": "Internal error",
                                                 "data": str(exc)})

    def serve(self):
        for line in self.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                self.send({"jsonrpc": "2.0", "id": None,
                           "error": {"code": -32700, "message": "Parse error", "data": str(exc)}})
                continue
            self.dispatch(message)
            if not self.running:
                break


def main():
    server = ACPServer()
    server.serve()


if __name__ == "__main__":
    main()
