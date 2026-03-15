"""Codebase tools — all operations scoped to the Pumpkin directory."""

import asyncio
import os
import re
import shlex

from lib.config import PUMPKIN_DIR

MAX_RESULT_CHARS = 10_000

# Commands the probe is allowed to run. Read-only exploration only.
ALLOWED_COMMANDS = frozenset({
    "cat", "head", "tail",          # file reading
    "grep", "egrep", "fgrep", "rg", # searching
    "find",                          # file discovery
    "ls", "tree",                    # directory listing
    "wc",                            # counting
    "sed",                           # line range extraction (sed -n '10,20p')
    "awk",                           # text processing
    "sort", "uniq", "cut", "tr",     # text processing
    "echo", "pwd", "basename", "dirname",  # basics
    "file", "stat",                  # file info
    "xargs",                         # piping helper
})

# Patterns that should never appear in any command
BLOCKED_PATTERNS = re.compile(
    r"(rm\s|rmdir|mv\s|chmod|chown|curl|wget|>|>>|mkfifo|nc\s|python|node\s|sudo|eval\s|exec\s)",
    re.IGNORECASE,
)


def _validate_command(cmd: str) -> str | None:
    """Validate a bash command. Returns error string if rejected, None if OK."""
    # Block redirects and dangerous patterns anywhere in the command
    if BLOCKED_PATTERNS.search(cmd):
        return f"Blocked: command contains a disallowed operation. Read-only commands only."

    # Parse the pipeline and check each segment's first token
    # Split on pipes, semicolons, &&, ||
    segments = re.split(r'\||\;|&&|\|\|', cmd)
    for segment in segments:
        segment = segment.strip()
        if not segment:
            continue
        try:
            tokens = shlex.split(segment)
        except ValueError:
            return f"Blocked: could not parse command."
        if not tokens:
            continue
        binary = os.path.basename(tokens[0])
        if binary not in ALLOWED_COMMANDS:
            return f"Blocked: '{binary}' is not allowed. Use: {', '.join(sorted(ALLOWED_COMMANDS))}"

    return None


async def _run(cmd: str, cwd: str | None = None, timeout: int = 120) -> str:
    """Run a shell command and return combined stdout+stderr."""
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        cwd=cwd or str(PUMPKIN_DIR),
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return f"Command timed out after {timeout}s: {cmd}"
    return stdout.decode(errors="replace")


def _truncate(result: str) -> str:
    """Truncate result if it exceeds MAX_RESULT_CHARS."""
    if len(result) <= MAX_RESULT_CHARS:
        return result
    return (
        result[:MAX_RESULT_CHARS]
        + f"\n\n[TRUNCATED — {len(result):,} chars, showing first {MAX_RESULT_CHARS:,}. "
        f"Narrow your search or use head/tail/sed to read specific line ranges.]"
    )


async def run_bash(command: str) -> str:
    """Run a validated bash command in the Pumpkin codebase directory."""
    error = _validate_command(command)
    if error:
        return error
    result = await _run(command)
    return _truncate(result)


async def write_file(path: str, content: str) -> str:
    """Write content to a file in the Pumpkin codebase."""
    resolved = (PUMPKIN_DIR / path).resolve()
    if not str(resolved).startswith(str(PUMPKIN_DIR.resolve())):
        raise ValueError(f"Path escapes Pumpkin directory: {path}")
    os.makedirs(os.path.dirname(resolved), exist_ok=True)
    with open(resolved, "w") as f:
        f.write(content)
    return f"Wrote {len(content)} bytes to {path}"


async def cargo_build() -> str:
    """Run cargo build and return output."""
    result = await _run("cargo build 2>&1", timeout=300)
    return _truncate(result)


async def cargo_run() -> str:
    """Start the Pumpkin server in background, return initial output."""
    proc = await asyncio.create_subprocess_shell(
        "cargo run 2>&1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        cwd=str(PUMPKIN_DIR),
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        return stdout.decode(errors="replace")
    except asyncio.TimeoutError:
        return "Server started (process still running). Ready for smoke testing."


async def server_kill() -> str:
    """Kill the running Pumpkin server process on port 25565."""
    result = await _run("lsof -ti :25565 | xargs kill -9 2>&1 || echo 'No process on port 25565'")
    return result.strip()


async def git_commit(message: str) -> str:
    """Stage all changes and commit."""
    await _run("git add -A")
    return await _run(f"git commit -m {shlex.quote(message)}")


async def git_diff() -> str:
    """Show current unstaged and staged changes."""
    unstaged = await _run("git diff")
    staged = await _run("git diff --cached")
    parts = []
    if staged.strip():
        parts.append(f"=== STAGED ===\n{staged}")
    if unstaged.strip():
        parts.append(f"=== UNSTAGED ===\n{unstaged}")
    result = "\n".join(parts) if parts else "No changes."
    return _truncate(result)
