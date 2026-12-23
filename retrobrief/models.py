"""Model providers: the local Claude Code CLI (default) or the GLM API."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request

from retrobrief.hook import CHILD_ENV
from retrobrief.retro import Model

CLAUDE_TIMEOUT_SECONDS = 300
GLM_TIMEOUT_SECONDS = 300
GLM_URL = "https://api.z.ai/api/paas/v4/chat/completions"
GLM_MAX_TOKENS = 4000
# Without these, every call also loads Claude Code's own instructions and the person's plugins,
# skills and connectors: 61,000 tokens in one setup, against 1,300 with them. Safe mode keeps the
# login and model settings. (--bare is as small, but doesn't work with a Claude subscription.)
LEAN_FLAGS = ["--safe-mode", "--system-prompt", "You write exactly what you are asked for, with no comments around it."]
DEFAULT_MODELS = {"claude": "sonnet", "glm": "glm-5.3"}


def claude_model(model: str) -> Model:
    if not shutil.which("claude"):
        raise RuntimeError("The 'claude' command was not found. Install Claude Code or use --provider glm.")

    def run(prompt: str, flags: list[str]) -> subprocess.CompletedProcess:
        command = ["claude", "-p", "--no-session-persistence", "--tools", "", "--model", model, "--output-format", "text"]
        env = {**os.environ, CHILD_ENV: "1"}  # Retrobrief's own hook stays quiet in this child session
        try:
            return subprocess.run(
                command + flags, input=prompt, capture_output=True, text=True, timeout=CLAUDE_TIMEOUT_SECONDS, env=env
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"Claude did not answer within {CLAUDE_TIMEOUT_SECONDS} seconds.") from error

    def complete(prompt: str) -> str:
        done = run(prompt, LEAN_FLAGS)
        if done.returncode != 0 and "unknown option" in done.stderr:  # an older Claude Code: the call only costs more
            done = run(prompt, [])
        if done.returncode != 0:
            raise RuntimeError(f"Claude failed (exit {done.returncode}): {done.stderr.strip()[:500]}")
        return done.stdout

    return complete


def glm_model(model: str) -> Model:
    key = os.environ.get("GLM_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Set GLM_API_KEY in your environment to use --provider glm.")

    def complete(prompt: str) -> str:
        body = json.dumps(
            {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": GLM_MAX_TOKENS}
        ).encode()
        request = urllib.request.Request(
            GLM_URL, data=body, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=GLM_TIMEOUT_SECONDS) as response:
                data = json.load(response)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"GLM API error {error.code}: {error.read().decode(errors='replace')[:500]}") from error
        except urllib.error.URLError as error:
            raise RuntimeError(f"Could not reach the GLM API: {error.reason}") from error
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise RuntimeError(f"Unexpected GLM reply: {str(data)[:500]}") from error

    return complete


def make_model(provider: str, model: str | None) -> Model:
    chosen = model or DEFAULT_MODELS[provider]
    return claude_model(chosen) if provider == "claude" else glm_model(chosen)
