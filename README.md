# Readme for the current folder

### What this project is
This is a **local coding agent called "Switchboard"**. It runs in-browser and uses an LLM (via OpenAI/Anthropic APIs or a local engine) to help you work on code inside your workspace. The agent can:

- Inspect files (`list_files`, `read_file`, `search_files`)
- Edit files (`write_file`, `edit_file`)
- Call external tools as functions
- Perform web search (optional tool)
- Think adaptively, cache prompts, and store server-side state (all optional)

### Files in the folder
| File | Purpose |
|------|---------|
| `switchboard.html` | Standalone HTML/JS frontend. It can run on its own by serving this file; it embeds an "embedded harness" that calls `/tool` endpoints. |
| `switchboard_server.py` | Simple Python HTTP server that serves `switchboard.html` and exposes the tool endpoints (`/tool`). Requires `harness.py`. Good for quick local runs from the command line or IDE. |
| `harness.py` | Reusable harness library: defines tools, API clients (Anthropic/OpenAI/chat), agent loop, web server logic, and approval flow. Also contains a full-featured browser UI that can be used directly in a separate window if desired. |
| `run.bat` | Windows batch file to start the server (`switchboard_server.py`) with all arguments passed through. Useful for quick starts from Explorer. |
| `__pycache__/` | Auto-generated Python bytecode cache. Safe to ignore or delete. |

### How it works (high level)
1. The frontend loads an embedded harness script that defines tool calls and a 25-step agent loop.
2. When the model replies with tool calls, the harness executes them via `harness.run_tool`, which may show an approval dialog for file changes.
3. Results are sent back to the model so it can reason over the results. The process repeats until no more tools are called or a step limit is reached.

### Running it
- **Quick start** (any OS):  
  ```bash
  python switchboard_server.py
  ```
  Then open the URL printed in the terminal (e.g., `http://127.0.0.1:6969/#!token`). Paste any token fragment you see after `#` into the browser bar if needed.

- **On Windows via batch**:  
  Double-click `run.bat` or run from a terminal:  
  ```bash
  .\run.bat
  ```

- **As a standalone HTML app** (no server required for UI):  
  Open `switchboard.html` in a browser, then set its "Base URL" to a local engine/router/gateway that supports CORS. The embedded harness will still call `/tool` endpoints if you start the Python server; otherwise it uses direct API calls configured in settings.

### Changing the workspace
The workspace is the folder the agent can read and edit. It defaults to the folder you start the server from. Use `--root` to choose another one:

```bash
python switchboard_server.py --root "path/to/project"
```

On Windows:

```bash
.\run.bat --root "C:\path\to\project"
```

### Settings (brief)
- **Connection**: Choose API format (`Anthropic Messages`, `OpenAI Responses`, or `Chat Completions`). Enter base URL and optional API key.  
- **System prompt**: Pick a preset (Coder, Philosophical, Terse, etc.) or type custom text.  
- **Model & parameters**: Select model, max tokens, stop sequences; optionally set temperature/top_p for models that support it. Click "Fetch" to load available models from the server.  
- **Options** (optional): Web search, adaptive thinking, prompt caching (`cache_control`), server-side state storage.  
- **Appearance**: Toggle light/dark/system theme.

### Chats
Create, switch, rename and delete chats at the top of the sidebar. With `switchboard_server.py` they are saved to `chats.json` beside the server (change with `--chats PATH`). Without the server they are kept in the browser's localStorage.

### Export
Export chat as TXT, Markdown, JSON, or PDF via Settings → Export Chat buttons.
