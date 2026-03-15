"""Codebase tools — all operations scoped to the Pumpkin directory."""

import asyncio
import os

from lib.config import PUMPKIN_DIR


def _resolve(path: str) -> str:
    """Resolve a relative path against PUMPKIN_DIR, rejecting traversal."""
    resolved = (PUMPKIN_DIR / path).resolve()
    if not str(resolved).startswith(str(PUMPKIN_DIR.resolve())):
        raise ValueError(f"Path escapes Pumpkin directory: {path}")
    return str(resolved)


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


async def read_file(path: str) -> str:
    """Read file contents from the Pumpkin codebase."""
    target = _resolve(path)
    try:
        with open(target) as f:
            return f.read()
    except FileNotFoundError:
        return f"File not found: {path}"
    except IsADirectoryError:
        return f"Path is a directory: {path}. Use list_dir instead."


async def list_dir(path: str) -> str:
    """List directory contents."""
    target = _resolve(path) if path else str(PUMPKIN_DIR)
    try:
        entries = sorted(os.listdir(target))
        lines = []
        for e in entries:
            full = os.path.join(target, e)
            suffix = "/" if os.path.isdir(full) else ""
            lines.append(f"{e}{suffix}")
        return "\n".join(lines) if lines else "(empty directory)"
    except FileNotFoundError:
        return f"Directory not found: {path}"


async def search_code(pattern: str, path: str | None = None) -> str:
    """Search codebase with ripgrep."""
    target = _resolve(path) if path else str(PUMPKIN_DIR)
    cmd = f"rg --no-heading --line-number --max-count 50 {_shell_quote(pattern)} {_shell_quote(target)}"
    result = await _run(cmd)
    return result if result.strip() else f"No matches for: {pattern}"


async def write_file(path: str, content: str) -> str:
    """Write content to a file in the Pumpkin codebase."""
    target = _resolve(path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w") as f:
        f.write(content)
    return f"Wrote {len(content)} bytes to {path}"


async def cargo_build() -> str:
    """Run cargo build and return output."""
    return await _run("cargo build 2>&1", timeout=300)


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
        # Server is still running — that's expected
        return "Server started (process still running). Ready for smoke testing."


async def server_kill() -> str:
    """Kill the running Pumpkin server process on port 25565."""
    result = await _run("lsof -ti :25565 | xargs kill -9 2>&1 || echo 'No process on port 25565'")
    return result.strip()


async def git_commit(message: str) -> str:
    """Stage all changes and commit."""
    await _run("git add -A")
    return await _run(f"git commit -m {_shell_quote(message)}")


async def git_diff() -> str:
    """Show current unstaged and staged changes."""
    unstaged = await _run("git diff")
    staged = await _run("git diff --cached")
    parts = []
    if staged.strip():
        parts.append(f"=== STAGED ===\n{staged}")
    if unstaged.strip():
        parts.append(f"=== UNSTAGED ===\n{unstaged}")
    return "\n".join(parts) if parts else "No changes."


def _shell_quote(s: str) -> str:
    """Quote a string for safe shell use."""
    return "'" + s.replace("'", "'\"'\"'") + "'"
