"""Talking to Claude: Claude Code in headless mode (your plan), or the API (optional).

Claude Code is run as:
    claude -p --output-format json --model sonnet --tools "" --setting-sources ""
           --system-prompt <ours> --json-schema <schema> --no-session-persistence
The flags keep it fast and clean: no tools, none of your personal CLAUDE.md,
hooks or plugins, and the answer comes back as validated JSON in
`structured_output`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time


from . import config


class AIError(Exception):
    """Something went wrong talking to Claude. `code` lets the UI show the right fix."""

    def __init__(self, message: str, code: str = "error", retry: bool = False):
        super().__init__(message)
        self.code = code
        self.retry = retry


def claude_path() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    for p in ("~/.local/bin/claude", "~/.claude/local/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        p = os.path.expanduser(p)
        if os.path.exists(p):
            return p
    return None


def auth_status() -> dict:
    """{'installed': bool, 'logged_in': bool, 'plan': str, 'version': str, 'error': str}"""
    exe = claude_path()
    if not exe:
        return {"installed": False, "logged_in": False}
    out = {"installed": True, "path": exe}
    try:
        v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
        out["version"] = v.stdout.strip().split(" ")[0]
        a = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=20)
        data = json.loads(a.stdout or "{}")
        out["logged_in"] = bool(data.get("loggedIn"))
        out["plan"] = data.get("subscriptionType") or data.get("authMethod") or ""
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as e:
        out["logged_in"] = False
        out["error"] = str(e)
    return out


def _classify(text: str) -> AIError:
    t = (text or "").lower()
    if any(k in t for k in ("not logged in", "please run /login", "invalid api key", "oauth", "authentication",
                            "unauthorized", "401")):
        return AIError("Claude Code isn't logged in. Open Terminal, run `claude`, and sign in with your "
                       "Claude account (then type /exit). Then press Retry.", "not_logged_in")
    if "limit" in t and any(k in t for k in ("usage", "reached", "hit your", "reset", "weekly", "session")):
        reset = re.search(r"reset[s]?\s*(?:at)?\s*([^\n.|]+)", text or "", re.I)
        when = f" It resets {reset.group(1).strip()}." if reset else ""
        return AIError("You've hit your Claude plan's usage limit." + when +
                       " Retry after it resets, or turn on the API key fallback in Settings.", "usage_limit")
    if any(k in t for k in ("autocompact", "context refilled", "prompt is too long", "context window",
                            "context length", "too many tokens")):
        return AIError("This part of the transcript was too much for Claude in one go.", "too_long")
    if any(k in t for k in ("overloaded", "529", "rate limit", "429", "timeout", "temporarily")):
        return AIError("Claude is busy right now. Retrying in a moment…", "busy", retry=True)
    return AIError("Claude Code returned an error: " + (text or "no details").strip()[:400], "error")


def _extract_json(text: str):
    """Fallback for when structured output is missing: pull the first JSON object out of text."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def run_claude_code(prompt: str, system: str, schema: dict, model: str = "sonnet",
                    timeout: int = 1200, proc_cb=None, effort: str | None = None, tick=None) -> dict:
    exe = claude_path()
    if not exe:
        raise AIError("Claude Code isn't installed. Install it with:\n"
                      "curl -fsSL https://claude.ai/install.sh | bash\nthen run `claude` once to sign in.",
                      "not_installed")
    cmd = [exe, "-p", "--output-format", "json", "--model", model, "--tools", "", "--setting-sources", "",
           "--system-prompt", system, "--json-schema", json.dumps(schema), "--no-session-persistence",
           # Don't load the MCP servers / claude.ai connectors (Canva, Drive, ...) linked to your account:
           # their tool definitions can fill Claude's context before it reads a word of the transcript.
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}']
    if effort:
        cmd += ["--effort", effort]
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)  # make sure Claude Code uses your plan login, not a stray key
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    with tempfile.TemporaryDirectory(prefix="clipzeft-claude-") as cwd:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, cwd=cwd, env=env)
        if proc_cb:
            proc_cb(proc)
        started = time.time()
        pending = prompt
        try:
            while True:  # wait in 5 s steps so the UI can show how long Claude has been thinking
                try:
                    stdout, stderr = proc.communicate(pending, timeout=5)
                    break
                except subprocess.TimeoutExpired:
                    pending = None
                    elapsed = time.time() - started
                    if tick:
                        tick(elapsed)
                    if elapsed > timeout:
                        proc.kill()
                        proc.communicate()
                        raise AIError(f"Claude took longer than {timeout // 60} minutes. Press Retry, or set "
                                      "Settings → Claude → Thinking effort to Low for faster answers.", "timeout")
        finally:
            if proc_cb:
                proc_cb(None)
    if proc.returncode in (-9, -15):
        raise AIError("Cancelled.", "cancelled")
    try:
        data = json.loads(stdout or "{}")
    except json.JSONDecodeError:
        raise _classify((stdout or "") + "\n" + (stderr or ""))
    if data.get("is_error") or data.get("subtype", "success") != "success":
        raise _classify(str(data.get("result") or data.get("subtype") or stderr))
    out = data.get("structured_output")
    if out is None:
        out = _extract_json(data.get("result", ""))
    if out is None:
        raise AIError("Claude answered but not in the expected format.", "bad_output", retry=True)
    return out


def run_api(prompt: str, system: str, schema: dict, settings: dict) -> dict:
    """Optional fallback through the Anthropic API (uses the API key from Settings)."""
    ai = settings["ai"]
    if not ai.get("api_key"):
        raise AIError("The API fallback is on, but no API key is saved in Settings.", "no_api_key")
    import anthropic

    client = anthropic.Anthropic(api_key=ai["api_key"], max_retries=3, timeout=600)
    model = ai.get("api_model") or "claude-opus-5-5"
    kwargs = {}
    if model in ("claude-opus-5-5", "claude-fable-5-1", "claude-opus-5", "claude-sonnet-5-5"):
        # Server-side refusal fallback: if this model declines, another model finishes the job.
        kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    try:
        resp = client.beta.messages.create(
            model=model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": strict_schema(schema)}},
            **kwargs,
        )
    except anthropic.AuthenticationError:
        raise AIError("The Anthropic API key in Settings was rejected. Check it and try again.", "bad_api_key")
    except anthropic.RateLimitError:
        raise AIError("The Anthropic API is rate-limiting this key. Try again in a minute.", "busy", retry=True)
    except anthropic.APIStatusError as e:
        raise AIError(f"The Anthropic API returned an error ({e.status_code}): {e.message}", "api_error",
                      retry=e.status_code >= 500)
    except anthropic.APIConnectionError:
        raise AIError("Couldn't reach the Anthropic API. Check your internet connection.", "offline", retry=True)
    if resp.stop_reason == "refusal":
        raise AIError("Claude declined to analyse this transcript.", "refusal")
    text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise AIError("The API answered but not in the expected format.", "bad_output", retry=True)


def strict_schema(schema: dict) -> dict:
    """The API's JSON mode wants additionalProperties: false and every property required."""
    s = json.loads(json.dumps(schema))

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"].keys())
            for k in ("minimum", "maximum", "minItems", "maxItems", "maxLength", "minLength"):
                node.pop(k, None)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(s)
    return s


def ask(prompt: str, system: str, schema: dict, validate, settings: dict | None = None,
        log=None, proc_cb=None, tick=None) -> dict:
    """Ask Claude, validate the answer, retry once on bad output or a busy service.

    validate(data) must return the cleaned data or raise ValueError.
    """
    settings = settings or config.load_settings()
    model = settings["ai"].get("claude_model", "sonnet")
    last: AIError | None = None
    use_api = False
    for attempt in range(3):
        try:
            if use_api:
                data = run_api(prompt, system, schema, settings)
            else:
                data = run_claude_code(prompt, system, schema, model, proc_cb=proc_cb,
                                       effort=settings["ai"].get("claude_effort") or None, tick=tick)
            return validate(data)
        except ValueError as e:
            last = AIError(f"Claude's answer didn't make sense ({e}).", "bad_output", retry=True)
            prompt = prompt + "\n\nIMPORTANT: your previous answer was invalid (" + str(e) + "). Follow the schema exactly."
        except AIError as e:
            last = e
            if e.code in ("not_logged_in", "usage_limit", "not_installed") and settings["ai"].get("api_fallback") \
                    and settings["ai"].get("api_key") and not use_api:
                if log:
                    log("Claude Code unavailable, using the API key fallback")
                use_api = True
                continue
            if not e.retry:
                raise
        if log:
            log(f"Retrying ({last})")
        time.sleep(4 * (attempt + 1))
    raise last or AIError("Claude couldn't produce an answer.")


def test_prompt(settings: dict | None = None) -> dict:
    """Tiny round trip used by the health check's 'Test Claude' button."""
    settings = settings or config.load_settings()
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    t = time.time()
    data = run_claude_code("Reply with ok = true.", "You are a health check.", schema,
                           "haiku", timeout=120)
    return {"ok": bool(data.get("ok")), "seconds": round(time.time() - t, 1)}


