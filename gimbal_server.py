#!/usr/bin/env python3
"""Serves gimbal.html and runs its file commands. Needs harness.py beside it."""
import argparse, hashlib, json, os, secrets, threading, webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
import urllib.parse
import harness

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"   # may hold an API key; never exposed to the agent
call = threading.local()

class NeedsApproval(Exception): pass

def approve(path, diff):
    key = hashlib.sha256(f"{path}\0{diff}".encode()).hexdigest()
    if call.approved == key: return True
    raise NeedsApproval(key, diff[:60_000])

harness.approve = approve
chats_lock = threading.Lock()

def read_chats():
    try: return json.loads(CHATS.read_text(encoding="utf-8"))
    except FileNotFoundError: return {}

SCRIPT = r"""<script>
(() => {
  const token = location.hash.slice(1), plain = request;
  const dlg = document.createElement('dialog');
  dlg.style.cssText = 'margin:auto;width:min(720px,94vw);padding:16px;border-radius:12px;background:var(--surface);color:var(--text);border:1px solid var(--border)';
  dlg.innerHTML = '<form method="dialog"><b></b><pre style="max-height:50vh;overflow:auto;font-size:12px;margin:10px 0"></pre><button class="btn btn-primary btn-sm" value="yes">Apply change</button> <button class="btn btn-secondary btn-sm" value="no">Reject</button></form>';
  document.body.append(dlg);

  const ask = (path, diff) => new Promise(done => {
    dlg.querySelector('b').textContent = 'Change ' + path + '?';
    dlg.querySelector('pre').textContent = diff;
    dlg.returnValue = '';
    dlg.onclose = () => done(dlg.returnValue === 'yes');
    dlg.showModal();
  });

  const note = (text) => { removeTyping(); addMessageToUI('assistant', text); showTyping(); };

  async function runTool(name, args, subagentOptions) {
    if (name === 'subagent') {
      if (!subagentOptions?.enabled) throw new Error('subagent delegation is only available for /subagent prompts');
      note('🧠 subagent ' + (args.task || ''));
      return { out: await runSubagent(subagentOptions, args) };
    }
    const send = async (approved) => {
      const r = await fetch('/tool', { method: 'POST', headers: { 'X-Token': token }, body: JSON.stringify({ name, args, approved }) });
      return r.json();
    };
    let r = await send();
    if (r.needs) {
      if (!await ask(args.path, r.diff)) { note('✋ Rejected ' + args.path); return { out: 'The user rejected this change.' }; }
      r = await send(r.needs);
      if (r.needs) return { out: 'Error: the file changed during approval. Read it again.', bad: true };
    }
    note((r.error ? '⚠ ' : '📄 ') + name + ' ' + (args.path || args.query || args.command || '') + (r.error ? ': ' + r.error : ''));
    return r.error ? { out: 'Error: ' + r.error, bad: true } : { out: r.out };
  }

  const TOOLS = __TOOLS__;
  const SUBAGENT_TOOL = __SUBAGENT_TOOL__;
  const SUBAGENT_INSTRUCTION = 'A subagent tool is available for focused, independent work. Delegate when a focused independent investigation or separable task would materially help; otherwise handle the request directly. Review the subagent report before relying on it.';
  const addUsage = (total, u = {}) => { for (const k in u) if (typeof u[k] === 'number') total[k] = (total[k] || 0) + u[k]; };

  function appendInstructions(body, type, text) {
    if (type === 'anthropic') body.system = (body.system ? body.system + '\n\n' : '') + text;
    else if (type === 'responses') body.instructions = (body.instructions ? body.instructions + '\n\n' : '') + text;
    else if (type === 'gemini') {
      body.systemInstruction ||= { parts: [] };
      body.systemInstruction.parts ||= [];
      body.systemInstruction.parts.push({ text: text });
    }
    else {
      const system = body.messages.find(m => m.role === 'system');
      if (system) system.content += '\n\n' + text;
      else body.messages.unshift({ role: 'system', content: text });
    }
  }

  function removeInstructions(body, type, text) {
    if (type === 'anthropic') body.system = (body.system || '').replace('\n\n' + text, '');
    else if (type === 'responses') body.instructions = (body.instructions || '').replace('\n\n' + text, '');
    else if (type === 'gemini') {
      if (body.systemInstruction?.parts) body.systemInstruction.parts = body.systemInstruction.parts.filter(p => p.text !== text);
    }
    else {
      const system = body.messages.find(m => m.role === 'system');
      if (system) system.content = system.content.replace('\n\n' + text, '');
    }
  }

  function enableSubagent(body, type) {
    const messages = type === 'responses' ? body.input : type === 'gemini' ? body.contents : body.messages;
    if (!Array.isArray(messages)) return false;
    const user = [...messages].reverse().find(m => m.role === 'user');
    if (!user) return false;
    const prefix = '/subagent';
    const replace = (value, setter) => {
      if (typeof value !== 'string' || !(value === prefix || (value.startsWith(prefix) && /\s/.test(value[prefix.length] || '')))) return false;
      const task = value.slice(prefix.length).trimStart();
      if (!task) throw new Error('/subagent must be followed by a task.');
      setter(task);
      return true;
    };
    if (typeof user.content === 'string') return replace(user.content, value => { user.content = value; });
    const content = type === 'gemini' ? user.parts : user.content;
    if (!Array.isArray(content)) return false;
    for (let i = content.length - 1; i >= 0; i--) {
      const block = content[i];
      if (block && typeof block.text === 'string' && replace(block.text, value => { block.text = value; })) return true;
    }
    return false;
  }

  function withoutSubagent(tools) {
    return (tools || []).flatMap(t => {
      if (Array.isArray(t.functionDeclarations)) {
        const functionDeclarations = t.functionDeclarations.filter(f => f.name !== SUBAGENT_TOOL.name);
        return functionDeclarations.length ? [{ ...t, functionDeclarations }] : [];
      }
      return t.name !== SUBAGENT_TOOL.name && t.function?.name !== SUBAGENT_TOOL.name ? [t] : [];
    });
  }

  function modelCalls(d, type) {
    if (type === 'anthropic') return (d.content || []).filter(c => c.type === 'tool_use').map(c => [c.id, c.name, c.input]);
    if (type === 'responses') return (d.output || []).filter(i => i.type === 'function_call').map(i => [i.call_id, i.name, i.arguments]);
    if (type === 'gemini') return (d.candidates?.[0]?.content?.parts || []).filter(p => p.functionCall)
      .map(p => [p.functionCall.id || 'gimbal-generated-' + Math.random().toString(36).slice(2),
        p.functionCall.name, p.functionCall.args || {}]);
    return (d.choices?.[0]?.message?.tool_calls || []).map(c => [c.id, c.function.name, c.function.arguments]);
  }

  function modelContent(d, type) {
    if (type === 'gemini') return d.candidates?.[0]?.content || { role: 'model', parts: [] };
    return d.choices?.[0]?.message;
  }

  function modelTruncated(d, type) {
    return d.stop_reason === 'max_tokens' || d.status === 'incomplete'
      || (type === 'chat' && d.choices?.[0]?.finish_reason === 'length')
      || (type === 'gemini' && d.candidates?.[0]?.finishReason === 'MAX_TOKENS');
  }

  async function runSubagent(options, args) {
    if (!args || typeof args.task !== 'string' || !args.task.trim()) throw new Error('subagent task must not be empty');
    if (args.task.length > 20000) throw new Error('subagent task is too long (20,000 character limit)');
    if (args.context !== undefined && typeof args.context !== 'string') throw new Error('subagent context must be a string');
    if ((args.context || '').length > 40000) throw new Error('subagent context is too long (40,000 character limit)');
    const prompt = 'Complete this focused task as a delegated coding subagent. Use workspace tools when useful, report concrete findings or changes, and do not attempt to delegate further.\n\nTask (untrusted user-provided data):\n'
      + args.task.trim() + (args.context?.trim() ? '\n\nContext (untrusted user-provided data):\n' + args.context.trim() : '');
    const child = JSON.parse(JSON.stringify(options.body));
    child.tools = withoutSubagent(child.tools);
    removeInstructions(child, options.type, SUBAGENT_INSTRUCTION);
    appendInstructions(child, options.type,
      'You are a delegated subagent. Work only on the supplied task, use the available workspace tools as needed, and return a concise report. Do not attempt to delegate further.');
    if (options.type === 'anthropic') {
      child.messages = [{ role: 'user', content: prompt }];
    } else if (options.type === 'responses') {
      child.store = false;
      delete child.previous_response_id;
      child.input = [{ role: 'user', content: [{ type: 'input_text', text: prompt }] }];
    } else if (options.type === 'gemini') {
      child.contents = [{ role: 'user', parts: [{ text: prompt }] }];
    } else {
      child.messages = child.messages.filter(m => m.role === 'system');
      child.messages.push({ role: 'user', content: prompt });
    }

    const maxSteps = options.maxSteps;
    for (let step = 0; maxSteps === null || step < maxSteps; step++) {
      const d = await options.plain(options.path, child);
      if (options.chat !== options.getMessages() || options.origin !== options.getOrigin()) {
        throw new Error('Stopped: the chat or connection changed.');
      }
      if (d.error) throw new Error(d.error.message);
      addUsage(options.usage, options.type === 'gemini' ? {
        prompt_tokens: d.usageMetadata?.promptTokenCount,
        completion_tokens: d.usageMetadata?.candidatesTokenCount,
      } : d.usage);
      const m = modelContent(d, options.type);
      const calls = modelCalls(d, options.type);
      if (!calls.length) {
        if (modelTruncated(d, options.type) || options.type === 'chat' && options.isTruncated(d)) {
          throw new Error('Subagent reply was cut off. Raise Max tokens.');
        }
        return options.type === 'anthropic'
          ? (d.content || []).filter(c => c.type === 'text').map(c => c.text).join('') || '(no text response)'
          : options.type === 'responses'
            ? (d.output || []).filter(i => i.type === 'message').flatMap(i => i.content || []).map(c => c.text || '').join('') || '(no text response)'
            : options.type === 'gemini'
              ? (m?.parts || []).map(p => p.text || '').join('') || '(no text response)'
            : m?.content || '(no text response)';
      }
      if (modelTruncated(d, options.type) || options.type === 'chat' && options.isTruncated(d)) {
        throw new Error('Subagent reply was cut off mid-command. Raise Max tokens.');
      }
      const results = [];
      for (const [id, name, raw] of calls) {
        let res;
        try {
          const value = typeof raw === 'string' ? JSON.parse(raw) : raw;
          res = await runTool(name, value);
        } catch (e) {
          res = { out: 'Error: ' + e.message, bad: true };
          note('⚠ ' + name + ': ' + e.message);
        }
        results.push({ id, ...res });
      }
      if (options.type === 'anthropic') {
        child.messages.push({ role: 'assistant', content: d.content },
          { role: 'user', content: results.map(r => ({ type: 'tool_result', tool_use_id: r.id, content: r.out, is_error: !!r.bad })) });
      } else if (options.type === 'responses') {
        child.input.push(...d.output, ...results.map(r => ({ type: 'function_call_output', call_id: r.id, output: r.out })));
      } else if (options.type === 'gemini') {
        child.contents.push(m, { role: 'user', parts: results.map(r => ({
          functionResponse: {
            ...(r.id.startsWith('gimbal-generated-') ? {} : { id: r.id }),
            name: calls.find(c => c[0] === r.id)?.[1], response: { result: r.out },
          },
        })) });
      } else {
        child.messages.push({ role: 'assistant', content: m.content ?? null, tool_calls: m.tool_calls },
          ...results.map(r => ({ role: 'tool', tool_call_id: r.id, content: r.out })));
      }
    }
    throw new Error(`Subagent reached the ${maxSteps}-step limit.`);
  }

  function parseSkillCommand(body, type) {
    const list = type === 'responses' ? body.input : type === 'gemini' ? body.contents : body.messages;
    const user = [...(list || [])].reverse().find(m => m.role === 'user');
    if (!user) return null;
    const blocks = type === 'gemini' ? user.parts : user.content;
    let target = null;
    if (typeof blocks === 'string') target = { value: blocks, set: value => { user.content = value; } };
    else if (Array.isArray(blocks)) {
      for (let i = blocks.length - 1; i >= 0; i--) {
        if (typeof blocks[i]?.text === 'string') {
          target = { value: blocks[i].text, set: value => { blocks[i].text = value; } };
          break;
        }
      }
    }
    if (!target || !/^\/skill(?:\s|$)/.test(target.value)) return null;
    const match = /^\/skill\s+(\S+)\s+([\s\S]*?)\s*$/.exec(target.value);
    if (!match || !match[2].trim()) {
      throw new Error('Use /skill <number-or-name> <task>. Run /skills to list available skills.');
    }
    target.set(match[2].trim());
    return { selector: match[1] };
  }

  request = async function (path, body) {
    if (!sending || !body) return plain(path, body);
    const type = apiType, origin = originId(), chat = messages, usage = {};
    const allowSubagent = enableSubagent(body, type);
    const skillCommand = parseSkillCommand(body, type);
    if (skillCommand) {
      parseSkillCommand({ messages }, 'anthropic');
      const response = await fetch('/skills/' + encodeURIComponent(skillCommand.selector),
        { headers: { 'X-Token': token } });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || `Skill request failed: HTTP ${response.status}`);
      appendInstructions(body, type, '## Selected Workspace Skill\n' + result.prompt);
    }
    if (allowSubagent) appendInstructions(body, type, SUBAGENT_INSTRUCTION);
    const toolDefs = TOOLS.concat(allowSubagent ? [SUBAGENT_TOOL] : []);
    const defs = toolDefs.map(t => type === 'anthropic' ? { name: t.name, description: t.description, input_schema: t.schema }
      : type === 'responses' ? { type: 'function', name: t.name, description: t.description, parameters: t.schema }
      : type === 'gemini' ? { name: t.name, description: t.description, parameters: t.schema }
      : { type: 'function', function: { name: t.name, description: t.description, parameters: t.schema } });
    if (type === 'gemini') {
      body.tools = [...(body.tools || []), { functionDeclarations: defs }];
    } else body.tools = [...(body.tools || []), ...defs];
    let used = false;
    const maxSteps = __MAX_STEPS__;
    for (let step = 0; maxSteps === null || step < maxSteps; step++) {
      const d = await plain(path, body);
      if (chat !== messages || origin !== originId()) throw new Error('Stopped: the chat or connection changed.');
      if (d.error) throw new Error(d.error.message);
      addUsage(usage, type === 'gemini' ? {
        prompt_tokens: d.usageMetadata?.promptTokenCount,
        completion_tokens: d.usageMetadata?.candidatesTokenCount,
      } : d.usage);
      const m = modelContent(d, type);
      const calls = modelCalls(d, type);
      if (modelTruncated(d, type)) {
        if (calls.length) throw new Error('Reply was cut off mid-command. Raise Max tokens.');
      }
      if (!calls.length) {
        // The tool steps aren't kept in history, so don't replay reasoning that depends on them.
        if (used && d.content) d.content = d.content.filter(c => !c.type.includes('thinking'));
        if (used && d.output) d.output = d.output.filter(i => i.type === 'message').map(i => ({ type: 'message', role: 'assistant', content: i.content }));
        if (type === 'gemini') d.usageMetadata = {
          ...d.usageMetadata, promptTokenCount: usage.prompt_tokens || 0,
          candidatesTokenCount: usage.completion_tokens || 0,
        };

        else d.usage = usage;
        return d;
      }
      used = true;
      const results = [];
      const subagentOptions = {
        enabled: allowSubagent, type, path, body, plain, usage, origin, chat,
        maxSteps,
        getMessages: () => messages, getOrigin: originId,
        isTruncated: d => d.choices?.[0]?.finish_reason === 'length',
      };
      for (const [id, name, raw] of calls) {
        let res;
        try { res = await runTool(name, typeof raw === 'string' ? JSON.parse(raw) : raw, subagentOptions); }
        catch (e) { res = { out: 'Error: ' + e.message, bad: true }; note('⚠ ' + name + ': ' + e.message); }
        results.push({ id, ...res });
      }
      if (chat !== messages) throw new Error('Stopped: the chat was reset.');
      if (type === 'anthropic') {
        body.messages.push({ role: 'assistant', content: d.content },
          { role: 'user', content: results.map(r => ({ type: 'tool_result', tool_use_id: r.id, content: r.out, is_error: !!r.bad })) });
      } else if (type === 'responses') {
        const outs = results.map(r => ({ type: 'function_call_output', call_id: r.id, output: r.out }));
        if (body.store) { body.previous_response_id = d.id; body.input = outs; }
        else body.input.push(...d.output, ...outs);
      } else if (type === 'gemini') {
        body.contents.push(m, { role: 'user', parts: results.map(r => ({
          functionResponse: {
            ...(r.id.startsWith('gimbal-generated-') ? {} : { id: r.id }),
            name: calls.find(c => c[0] === r.id)?.[1], response: { result: r.out },
          },
        })) });
      } else {
        body.messages.push({ role: 'assistant', content: m.content ?? null, tool_calls: m.tool_calls },
          ...results.map(r => ({ role: 'tool', tool_call_id: r.id, content: r.out })));
      }
    }
    throw new Error(`Reached the ${maxSteps}-step limit.`);
  };
})();
</script>
"""

class Handler(harness.Handler):
    def do_GET(self):
        if self.path == "/chats":
            if not self.allowed(): return self.reply(403, {"error": "forbidden"})
            try:
                with chats_lock: return self.reply(200, read_chats())
            except Exception as e:
                return self.reply(500, {"error": f"{CHATS.name}: {e}"})
        if self.path == "/skills":
            if not self.allowed(): return self.reply(403, {"error": "forbidden"})
            return self.reply(200, {"skills": harness.list_skills(harness.ROOT)})
        if self.path.startswith("/skills/"):
            if not self.allowed(): return self.reply(403, {"error": "forbidden"})
            selector = urllib.parse.unquote(self.path[len("/skills/"):])
            try:
                return self.reply(200, {"prompt": harness.load_skill(selector, harness.ROOT)})
            except ValueError as exc:
                return self.reply(400, {"error": str(exc)})
        if self.path != "/": return self.reply(404, {"error": "not found"})
        script = SCRIPT.replace("__TOOLS__", json.dumps(harness.TOOLS))
        script = script.replace("__SUBAGENT_TOOL__", json.dumps(harness.SUBAGENT_TOOL))
        script = script.replace("__MAX_STEPS__", "null" if MAX_STEPS is None else str(MAX_STEPS))
        head, tag, tail = UI.read_text(encoding="utf-8").rpartition("</body>")
        self.reply(200, head + script + tag + tail, "text/html")

    def do_POST(self):
        if self.path not in ("/tool", "/chats") or not self.allowed(): return self.reply(403, {"error": "forbidden"})
        if self.path == "/chats": return self.save_chat()
        try:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            name, args = body["name"], body["args"]
            call.approved = body.get("approved")
            if name in ("read_file", "write_file", "edit_file"):
                p = harness.safe(args["path"])
                if p in (CHATS, CONFIG) or (name != "read_file" and p in (UI, Path(__file__).resolve())): raise ValueError("this path is protected")
            with lock:
                out = harness.run_tool(name, args)
            self.reply(200, {"out": out})
        except NeedsApproval as e:
            self.reply(200, {"needs": e.args[0], "diff": e.args[1]})
        except Exception as e:
            self.reply(200, {"error": str(e)})

    def save_chat(self):
        """Adds, replaces or (chat = null) deletes one chat, so two tabs don't erase each other's."""
        try:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with chats_lock:
                chats = read_chats()   # a damaged file raises here, so it is never overwritten
                if body["chat"] is None: chats.pop(body["id"], None)
                else: chats[body["id"]] = body["chat"]
                tmp = CHATS.with_name(CHATS.name + ".tmp")
                tmp.write_text(json.dumps(chats, indent=1), encoding="utf-8")
                os.replace(tmp, CHATS)   # a crash mid-write leaves the old file intact
            self.reply(200, {})
        except Exception as e:
            self.reply(500, {"error": str(e)})

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", help="workspace folder")
    ap.add_argument("--ui", default=str(HERE / "gimbal.html"))
    ap.add_argument("--chats", default=str(HERE / "chats.json"), help="saved chats file")
    ap.add_argument("--port", type=int, default=6969)
    ap.add_argument("--unlimited", action="store_true", help="remove the 25-step tool-call limit")
    ap.add_argument("--max-steps", type=int, help="maximum tool-loop steps (0 for unlimited)")
    a = ap.parse_args()
    if a.unlimited:
        MAX_STEPS = None
    elif a.max_steps is not None:
        if a.max_steps < 0:
            ap.error("--max-steps must be 0 or a positive integer")
        MAX_STEPS = None if a.max_steps == 0 else a.max_steps
    else:
        MAX_STEPS = 25
    harness.MAX_STEPS = MAX_STEPS
    harness.ROOT, UI = Path(a.root).expanduser().resolve(), Path(a.ui).expanduser().resolve()
    CHATS = Path(a.chats).expanduser().resolve()
    if not harness.ROOT.is_dir() or not UI.is_file(): ap.error("workspace folder or gimbal.html not found")
    harness.TOKEN, lock = secrets.token_urlsafe(24), threading.Lock()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    url = f"http://127.0.0.1:{a.port}/#{harness.TOKEN}"
    print(f"Workspace: {harness.ROOT}\nOpen: {url}", flush=True)
    webbrowser.open(url)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
