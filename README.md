# Gimbal — Local AI Coding Agent

A browser-based local coding agent that leverages LLMs to help you work on code directly within your workspace.

---

## What is Gimbal?

Gimbal is a **local coding assistant** that runs in your browser and uses an LLM (via OpenAI, Anthropic, Google Gemini APIs, or local engines) to:

- Inspect files (`list_files`, `read_file`, `search_files`)
- Edit files (`write_file`, `edit_file`)
- Call external tools as functions
- Perform web search (optional tool)
- Think adaptively and maintain state across sessions

---

## Quick Start

### Option 1: Run from command line
```bash
python gimbal_server.py
# or on Windows:
.\gimbal.bat
```
Then open the URL printed in the terminal (e.g., `http://127.0.0.1:6969/#!token`).

### Option 2: Run as standalone HTML app
Open `gimbal.html` directly in a browser and configure your API settings in the UI.

---

## Workspace Configuration

Gimbal defaults to the folder you start it from. To use a different workspace:

```bash
python gimbal_server.py --root "path/to/project"
# or on Windows:
.\gimbal.bat --root "C:\path\to\project"
```

### Workspace Skills

Place `skill.md` or `SKILL.md` files anywhere inside the workspace. Gimbal discovers
them recursively but does not load their contents unless you explicitly select one.
Use `/skills` to list them, then start a request with `/skill <number-or-name> <task>`
to apply one skill to that request only. Directories named `.git`, `node_modules`,
`__pycache__`, `.venv`, and `venv` are ignored. Each skill file is limited to 400 KB.

---

## Project Structure

| File | Purpose |
|------|---------|
| `gimbal.html` | Standalone HTML/JS frontend with embedded harness. Can run independently by serving this file; embeds an "embedded harness" that calls `/tool` endpoints when connected to a server. |
| `gimbal_cli.py` | Launcher started by `gimbal.bat`. Offers menu: CLI chat, web UI, or setup wizard. Contains the CLI agent implementation. Requires `harness.py`. |
| `config.json` | Your saved settings (API format, model, key, workspace, port). **Not included** in repository — generated on first run. Do not commit your API key! |
| `gimbal_server.py` | Simple Python HTTP server that serves `gimbal.html` and exposes tool endpoints (`/tool`). Requires `harness.py`. Ideal for quick local runs from command line or IDE. |
| `harness.py` | Core reusable harness library: defines tools, API clients (Anthropic/OpenAI/chat), agent loop, web server logic, approval flow. Also includes a full-featured browser UI usable as a standalone app. |
| `gimbal.bat` | Windows batch launcher for `gimbal_cli.py`. Passes arguments through and useful for quick starts from Explorer. |
| `__pycache__/` | Auto-generated Python bytecode cache. Safe to ignore or delete. |

---

## How It Works (High Level)

1. The frontend loads an embedded harness script that defines tool calls and a 25-step agent loop.
2. When the model replies with tool calls, the harness executes them via `harness.run_tool`, which may display an approval dialog for file changes.
3. Results are sent back to the model so it can reason over them. The process repeats until no more tools are called or a step limit is reached.

---

## CLI Commands (when running in terminal)

- `/help` — List available commands
- `/clear` — Clear the chat history
- `/markdown` — Toggle Markdown rendering for model replies
- `/model [name]` — Set the active model name
- `/models` — Fetch and display available models from the server
- `/root [path]` — Change workspace root for this session
- `/skills` — List discovered workspace skills
- `/skill number task` — Use one skill for this request only
- `/subagent task` — Let the agent delegate focused, independent work to a subagent
- `/unlimited [task]` — Toggle the CLI step limit, or remove it for this request when given a task
- `/auto` — Auto-approve file change prompts
- `/config` — Show current configuration
- `/web` — Open the web UI in a browser tab
- `/exit` — Exit the CLI

**File changes** show a coloured diff and prompt `y / n / a(lways)`. Press `Ctrl+C` to interrupt a running turn.

**Attach files:** Drag one or more files from your file manager into the CLI prompt and press Enter. The terminal pastes their paths; Gimbal includes the UTF-8 text contents with your request. Files must be inside the configured workspace.

Prompt directives can be combined before the task, for example `/skill testing /subagent /unlimited review this change`. Supported directives are `/skill <number-or-name>`, `/subagent`, and `/unlimited`; they work in the CLI, browser UI, and ACP. `/unlimited` removes the step limit for that request only. The delegated agent gets an isolated conversation and the same workspace tools and approval rules; it cannot delegate further.

PDF attachments are parsed into page-labelled text in the browser. In CLI, MCP, and ACP modes, `read_file` and `parse_pdf` extract PDF text when `pypdf`, `PyPDF2`, or `pdftotext` is available.

The API key can also come from the `HARNESS_API_KEY` environment variable (takes priority over `config.json`). Note: The agent cannot read or edit `config.json`.

---

## Running Options

| Option | Command | Description |
|--------|---------|-------------|
| **Quick start** | `python gimbal_server.py` | Starts the web server; open printed URL to access UI. |
| **Windows batch** | Double-click `gimbal.bat` or run `.\gimbal.bat` | Windows launcher with setup menu. |
| **CLI only** | `python gimbal_cli.py --cli` | Run CLI chat without menu. |
| **Web UI only** | `python gimbal_cli.py --web` | Open browser UI directly. |
| **Setup wizard** | `python gimbal_cli.py --setup` | Re-run setup to configure settings. |

### Command-Line Flags

- `--cli` / `--web` — Skip the startup menu, go straight to CLI or web mode
- `--setup` — Re-run the setup wizard
- `--root PATH` — Override workspace root for one run
- `--port PORT` — Override server port (default: 6969)
- `--acp` — Run Gimbal as a newline-delimited JSON-RPC Agent Client Protocol (ACP) agent on stdio
- `--mcp` — Run Gimbal as a newline-delimited JSON-RPC Model Context Protocol (MCP) stdio server

---

## Configuration & Settings

### Connection Settings
- **API Format**: Choose between *Anthropic Messages*, *OpenAI Responses*, *Chat Completions*, or *Google Gemini*
- **Base URL & API Key**: Enter your LLM provider's base URL and optional key
- **Model Selection**: Click "Fetch" to load available models; pick by number, narrow with `/text`, press `r` to re-fetch

Gemini uses the Google Generative Language API (`https://generativelanguage.googleapis.com`) and supports model discovery and function calling. Supply a Gemini API key in settings or through `HARNESS_API_KEY`.

### System Prompt
Select a preset (Coder, Philosophical, Terse, etc.) or type custom instructions.

### Advanced Options
- Web search
- Adaptive thinking
- Prompt caching (`cache_control`)
- Server-side state storage

---

## Chats & Export

**Creating chats:** Create new chat sessions at the top of the sidebar.  
**Storage:** With `gimbal_server.py` they are saved to `chats.json` beside the server (change via `--chats PATH`). Without a server, chats use browser localStorage.

**Export formats:** TXT, Markdown, JSON, PDF — available from Settings → Export Chat buttons.

---

## Troubleshooting

- **Model fetch fails?** The setup will still let you type a model name manually if fetching fails.
- **CORS issues with standalone HTML?** Configure your local engine/router/gateway to support CORS when using `gimbal.html` without the Python server.
- **API key conflicts?** Environment variable `HARNESS_API_KEY` takes priority over settings in `config.json`.

---

## License & Credits

This project provides a local coding agent framework powered by LLMs. See individual files for licensing details.
