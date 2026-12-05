"""Use the user's signed-in native CLI for a single benchmark response."""

import json
import subprocess
import tempfile


def invoke(args, timeout, *, message=None, cwd=None):
    result = subprocess.run(
        args, input=message, cwd=cwd, capture_output=True, text=True, timeout=timeout
    )
    if result.returncode:
        raise ValueError(f"{args[0]} {args[1]} exited with status {result.returncode}")
    return result.stdout


def check_subscription(backend, timeout):
    if backend == "codex":
        result = subprocess.run(
            ["codex", "login", "status"], capture_output=True, text=True, timeout=timeout
        )
        status = result.stdout + result.stderr
        if result.returncode or "logged in using chatgpt" not in status.casefold():
            raise ValueError("Codex needs an active ChatGPT sign-in for the subscription runner")
    else:
        status = json.loads(invoke(["claude", "auth", "status", "--json"], timeout))
        if not status.get("loggedIn") or status.get("authMethod") != "claude.ai":
            raise ValueError("Claude Code needs an active claude.ai sign-in for the subscription runner")


def codex_answer(raw):
    answer = None
    for line in raw.splitlines():
        event = json.loads(line)
        if event.get("type") in {"error", "turn.failed"}:
            raise ValueError("Codex reported a failed turn")
        if event.get("type") != "item.completed":
            continue
        item = event["item"]
        if item["type"] == "agent_message":
            answer = item["text"]
        elif item["type"] != "reasoning":
            raise ValueError(f"Codex returned an unexpected item type: {item['type']}")
    if not isinstance(answer, str):
        raise ValueError("Codex returned no final text")
    return answer


def claude_answer(raw):
    result = json.loads(raw)
    if result.get("is_error") or result.get("permission_denials") or result.get("num_turns") != 1:
        raise ValueError("Claude Code returned an error or a result outside a single text turn")
    answer = result.get("result")
    if not isinstance(answer, str):
        raise ValueError("Claude Code returned no final text")
    return answer


def request_response(backend, model, message, timeout, *, reasoning_effort=None):
    with tempfile.TemporaryDirectory(prefix="industry-bench-case-") as cwd:
        if backend == "codex":
            args = [
                "codex", "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                "--sandbox", "read-only", "--disable", "shell_tool", "--disable", "apps", "--disable", "plugins",
                "--disable", "memories", "--disable", "hooks", "-c", 'approval_policy="never"',
                "-c", 'web_search="disabled"',
                "-c", 'forced_login_method="chatgpt"', "--model", model,
            ]
            if reasoning_effort is not None:
                args.extend(["-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}"])
            return codex_answer(invoke([*args, "-"], timeout, message=message, cwd=cwd))

        args = [
            "claude", "--print", "--safe-mode", "--no-session-persistence", "--no-chrome",
            "--tools", "", "--strict-mcp-config", "--output-format", "json", "--model", model,
            "--system-prompt", "Answer the benchmark prompt in the requested output format.",
        ]
        return claude_answer(invoke(args, timeout, message=message, cwd=cwd))
