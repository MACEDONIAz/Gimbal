#!/usr/bin/env python3
"""Model Context Protocol (MCP) adapter for Gimbal.

This module speaks MCP over newline-delimited JSON-RPC on stdin/stdout.
It exposes Gimbal's existing workspace tools without changing the CLI or web UI.
"""

import json
import sys
import threading
from pathlib import Path

import harness


SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]


class MCPError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class MCPServer:
    def __init__(self, stdin=None, stdout=None, err=None, auto_approve=False):
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.err = err or sys.stderr
        self.auto_approve = auto_approve
        self.lock = threading.Lock()
        self.running = True
        self.initialized = False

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

    def initialize(self, params):
        requested = params.get("protocolVersion")
        protocol_version = (
            requested if requested in SUPPORTED_PROTOCOL_VERSIONS
            else LATEST_PROTOCOL_VERSION
        )
        return {
            "protocolVersion": protocol_version,
            "capabilities": {
                "tools": {"listChanged": False},
            },
            "serverInfo": {
                "name": "Gimbal",
                "title": "Gimbal",
                "version": "1.0",
            },
            "instructions": (
                "Gimbal workspace tools can inspect and modify files inside "
                "the configured workspace."
            ),
        }

    def tools_list(self, params):
        tools = []
        for definition in harness.TOOLS:
            tools.append({
                "name": definition["name"],
                "description": definition["description"],
                "inputSchema": definition["schema"],
            })
        return {"tools": tools}

    def tools_call(self, params):
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not name:
            raise MCPError(-32602, "name is required")
        if not isinstance(arguments, dict):
            raise MCPError(-32602, "arguments must be an object")
        if name not in {definition["name"] for definition in harness.TOOLS}:
            raise MCPError(-32602, "Unknown tool: " + name)

        original_approve = harness.approve
        if not self.auto_approve:
            def reject_approval(path, diff):
                return False
            harness.approve = reject_approval
        else:
            harness.approve = lambda path, diff: True

        try:
            output = harness.run_tool(name, arguments)
            is_error = False
        except Exception as exc:
            output = "Error: " + str(exc)
            is_error = True
        finally:
            harness.approve = original_approve

        return {
            "content": [{"type": "text", "text": output}],
            "isError": is_error,
        }

    def dispatch(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            if isinstance(message, dict) and message.get("id") is not None:
                self.respond(message.get("id"), error={
                    "code": -32600,
                    "message": "Invalid Request",
                })
            return

        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params") or {}

        if method is None:
            return

        try:
            if method == "initialize":
                result = self.initialize(params)
            elif method == "notifications/initialized":
                self.initialized = True
                return
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = self.tools_list(params)
            elif method == "tools/call":
                result = self.tools_call(params)
            elif method in ("shutdown", "exit"):
                self.running = False
                result = {}
            else:
                raise MCPError(-32601, "Method not found: " + method)

            if request_id is not None:
                self.respond(request_id, result=result)
        except MCPError as exc:
            if request_id is not None:
                error = {"code": exc.code, "message": exc.message}
                if exc.data is not None:
                    error["data"] = exc.data
                self.respond(request_id, error=error)
        except Exception as exc:
            if request_id is not None:
                self.respond(request_id, error={
                    "code": -32603,
                    "message": "Internal error",
                    "data": str(exc),
                })

    def serve(self):
        for line in self.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
                if isinstance(message, list):
                    raise MCPError(-32600, "Batch requests are not supported")
            except MCPError as exc:
                self.send({"jsonrpc": "2.0", "id": None, "error": {
                    "code": exc.code,
                    "message": exc.message,
                }})
                continue
            except json.JSONDecodeError as exc:
                self.send({"jsonrpc": "2.0", "id": None, "error": {
                    "code": -32700,
                    "message": "Parse error",
                    "data": str(exc),
                }})
                continue
            self.dispatch(message)
            if not self.running:
                break


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Gimbal Model Context Protocol stdio server")
    parser.add_argument("--root", default=".", help="workspace folder")
    parser.add_argument("--auto-approve", action="store_true",
                        help="allow file changes and commands without interactive approval")
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        parser.error("workspace folder not found: " + str(root))
    harness.ROOT = root

    MCPServer(auto_approve=args.auto_approve).serve()


if __name__ == "__main__":
    main()
