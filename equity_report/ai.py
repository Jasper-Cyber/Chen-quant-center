"""
Text model services that can write the report's AI parts:
  - ChatGPT (OpenAI API) and Gemini (Google AI API), called with the user's own API key over plain HTTPS;
  - Claude through the user's own Claude plan: the official Claude Code program, signed in with the user's Claude
    account, is run on this computer (claude -p). This package never sees or stores that sign-in.
A narrator receives a complete(prompt) -> text function from make_completion().
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional

OPENAI_URL = "https://api.openai.com/v1"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
TIMEOUT_SECONDS = 90
CLAUDE_CODE_TIMEOUT_SECONDS = 240

# Default models: Google keeps "gemini-flash-latest" pointing at its current Flash model; OpenAI has no such alias,
# so the user can pick any model their key offers (list_models). Claude Code takes the aliases sonnet / opus / haiku,
# which always mean the current version.
PROVIDERS = {
    "claude_code": {"label": "Claude (your plan, via Claude Code)", "default_model": "sonnet", "needs_key": False,
                    "models": ["sonnet", "opus", "haiku"]},
    "chatgpt": {"label": "ChatGPT (OpenAI API)", "default_model": "gpt-5.5", "needs_key": True,
                "key_help": "https://platform.openai.com/api-keys"},
    "gemini": {"label": "Gemini (Google API)", "default_model": "gemini-flash-latest", "needs_key": True,
               "key_help": "https://aistudio.google.com/apikey"},
}
# Claude Code's own coding-assistant instructions are replaced by this, which also keeps each request small
CLAUDE_CODE_SYSTEM_PROMPT = ("You write the summary section of equity research reports, strictly from the facts you "
                             "are given. Answer with the summary text only.")


class AIServiceError(Exception):
    """The AI service could not answer (no key, wrong key or model, quota, network, not signed in)."""


def _session(session):
    if session is not None:
        return session
    import requests
    return requests


def _error_text(response) -> str:
    try:
        body = response.json()
        error = body.get("error", body)
        message = error.get("message") if isinstance(error, dict) else str(error)
    except ValueError:
        message = response.text[:200]
    return f"HTTP {response.status_code}: {message}"


def openai_complete(prompt: str, api_key: str, model: str, session=None) -> str:
    """One answer from the OpenAI Chat Completions API."""
    if not api_key:
        raise AIServiceError("no OpenAI API key is set")
    try:
        response = _session(session).post(
            f"{OPENAI_URL}/chat/completions", timeout=TIMEOUT_SECONDS,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": model, "messages": [{"role": "user", "content": prompt}]})
    except Exception as e:
        raise AIServiceError(f"could not reach OpenAI: {e}") from e
    if response.status_code != 200:
        raise AIServiceError(f"OpenAI answered {_error_text(response)}")
    choices = response.json().get("choices") or []
    text = (choices[0].get("message") or {}).get("content") if choices else None
    if not text:
        raise AIServiceError("OpenAI returned no text")
    return text


def gemini_complete(prompt: str, api_key: str, model: str, session=None) -> str:
    """One answer from the Gemini generateContent API (the key goes in a header, not the URL)."""
    if not api_key:
        raise AIServiceError("no Gemini API key is set")
    model = model.removeprefix("models/")
    try:
        response = _session(session).post(
            f"{GEMINI_URL}/models/{model}:generateContent", timeout=TIMEOUT_SECONDS,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={"contents": [{"role": "user", "parts": [{"text": prompt}]}]})
    except Exception as e:
        raise AIServiceError(f"could not reach Gemini: {e}") from e
    if response.status_code != 200:
        raise AIServiceError(f"Gemini answered {_error_text(response)}")
    candidates = response.json().get("candidates") or []
    parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text:
        reason = candidates[0].get("finishReason") if candidates else "no candidates"
        raise AIServiceError(f"Gemini returned no text ({reason})")
    return text


# ---------- Claude through the user's plan (Claude Code) ----------

def _version(folder_name: str) -> tuple:
    match = re.search(r"claude-code-(\d+(?:\.\d+)*)", folder_name)
    return tuple(int(x) for x in match.group(1).split(".")) if match else ()


def find_claude_code(preferred: str = "") -> Optional[str]:
    """
    The Claude Code program: the path set in Settings, else a `claude` command (standalone install), else the newest
    copy inside an editor's Claude Code extension (the VS Code extension carries its own program).
    """
    if preferred and Path(preferred).is_file():
        return preferred
    found = shutil.which("claude")
    if found:
        return found
    exe = "claude.exe" if os.name == "nt" else "claude"
    candidates = []
    for editor in (".vscode", ".vscode-insiders", ".cursor", ".windsurf", ".vscode-oss"):
        for folder in (Path.home() / editor / "extensions").glob("anthropic.claude-code-*"):
            path = folder / "resources" / "native-binary" / exe
            if path.is_file():
                candidates.append((_version(folder.name), str(path)))
    return max(candidates)[1] if candidates else None


def _run_claude_code(executable: str, args: list, input_text: Optional[str], timeout: int):
    """Runs Claude Code with the user's own Claude sign-in: an API key in the environment would bill the API
    instead, and the variables of a surrounding Claude Code session would stop it from starting."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    workdir = Path(tempfile.gettempdir()) / "chenquant_claude"  # no project files or instructions around it
    workdir.mkdir(exist_ok=True)
    kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "env": env,
              "cwd": str(workdir), "timeout": timeout, "input": input_text}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run([executable] + args, **kwargs)


def claude_code_status(preferred: str = "") -> dict:
    """Where Claude Code is and how it is signed in ({"path", "logged_in", "auth_method", "error"}); uses no usage."""
    path = find_claude_code(preferred)
    status = {"path": path, "logged_in": False, "auth_method": None, "error": None}
    if not path:
        status["error"] = "Claude Code was not found"
        return status
    try:
        proc = _run_claude_code(path, ["auth", "status"], None, 30)
        data = json.loads(proc.stdout)
        status.update(logged_in=bool(data.get("loggedIn")), auth_method=data.get("authMethod"))
    except Exception as e:
        status["error"] = f"could not ask Claude Code: {e}"
    return status


def claude_code_complete(prompt: str, model: str = "", executable: str = "") -> str:
    """One answer from Claude through the user's Claude plan: Claude Code with no tools and no saved session."""
    path = find_claude_code(executable)
    if not path:
        raise AIServiceError("Claude Code was not found (install Claude Code, or its VS Code extension, and sign in)")
    args = ["-p", "--tools", "", "--no-session-persistence", "--strict-mcp-config", "--output-format", "json",
            "--system-prompt", CLAUDE_CODE_SYSTEM_PROMPT]
    if model:
        args += ["--model", model]
    try:
        proc = _run_claude_code(path, args, prompt, CLAUDE_CODE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise AIServiceError(f"Claude Code did not answer within {CLAUDE_CODE_TIMEOUT_SECONDS} seconds")
    except OSError as e:
        raise AIServiceError(f"could not start Claude Code: {e}") from e
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        raise AIServiceError(f"Claude Code failed: {detail[:300]}")
    if data.get("is_error") or data.get("subtype") != "success":
        raise AIServiceError(f"Claude Code: {data.get('result') or data.get('subtype') or 'no answer'}")
    text = (data.get("result") or "").strip()
    if not text:
        raise AIServiceError("Claude Code returned no text")
    return text


# ---------- common ----------

def list_models(provider: str, api_key: str = "", session=None) -> list:
    """Model names usable for text, newest-looking first (for the Settings list)."""
    if provider == "claude_code":
        return list(PROVIDERS["claude_code"]["models"])
    if not api_key:
        raise AIServiceError("enter the API key first")
    http = _session(session)
    try:
        if provider == "chatgpt":
            response = http.get(f"{OPENAI_URL}/models", headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
        else:
            response = http.get(f"{GEMINI_URL}/models", headers={"x-goog-api-key": api_key},
                                params={"pageSize": 1000}, timeout=30)
    except Exception as e:
        raise AIServiceError(f"could not reach the service: {e}") from e
    if response.status_code != 200:
        raise AIServiceError(_error_text(response))
    body = response.json()
    if provider == "chatgpt":
        skip = ("audio", "realtime", "tts", "transcribe", "image", "embedding", "moderation", "dall-e", "whisper",
                "search", "computer-use", "codex", "babbage", "davinci")
        names = [m["id"] for m in body.get("data", [])
                 if m.get("id", "").startswith(("gpt-", "o")) and not any(s in m["id"] for s in skip)]
    else:
        names = [m["name"].removeprefix("models/") for m in body.get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", []) and "gemini" in m.get("name", "")]
    return sorted(set(names), reverse=True)


def make_completion(provider: str, api_key: str = "", model: str = "", session=None,
                    executable: str = "") -> Callable[[str], str]:
    """complete(prompt) -> text for TextModelNarrator."""
    if provider not in PROVIDERS:
        raise ValueError(f"unknown AI provider '{provider}' (use {', '.join(PROVIDERS)})")
    model = model or PROVIDERS[provider]["default_model"]
    if provider == "claude_code":
        return lambda prompt: claude_code_complete(prompt, model, executable)
    call = openai_complete if provider == "chatgpt" else gemini_complete
    return lambda prompt: call(prompt, api_key, model, session)
