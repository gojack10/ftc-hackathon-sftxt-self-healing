"""Codebase tools — all operations scoped to the Pumpkin directory."""

import asyncio
import os
import re
import shlex
import signal
from pathlib import Path

from lib.config import PUMPKIN_DIR

MAX_RESULT_CHARS = 20_000  # ~5K tokens

# Commands the probe is allowed to run.
ALLOWED_COMMANDS = frozenset({
    "cat", "head", "tail",              # file reading
    "grep",                               # searching
    "find",                              # file discovery
    "ls",                                # directory listing
    "wc",                                # counting
    "sed", "awk",                        # text processing (read-only)
    "sort", "uniq", "cut", "tr",         # text processing
    "echo", "pwd", "basename", "dirname",  # basics
    "file", "stat",                      # file info
    "xargs",                             # piping helper
    "cargo",                             # build & run
    "git",                               # version control
    "kill", "lsof",                      # process management
    "diff",                              # file comparison
    "timeout",                           # command timeout control
})

# Patterns that should never appear in any command.
# Source file mutations must go through create_file / replace_in_file.
BLOCKED_PATTERNS = re.compile(
    r"("
    r"rm\s|rmdir|mv\s|chmod|chown|curl|wget|>|>>|mkfifo|python|node\s|sudo|eval\s|exec\s"
    r"|git\s+reset\s+--hard"
    r"|git\s+checkout"
    r"|git\s+clean"
    r"|sed\s+-i|sed\s+--in-place"
    r"|tee\s"
    r"|cargo\s+.*--workspace"
    r"|cargo\s+.*--all"
    r"|--quiet"
    r")",
    re.IGNORECASE,
)


def _shell_split_segments(cmd: str) -> list[str]:
    """Split a command on unquoted shell operators (| ; && ||).

    Unlike re.split, this respects single and double quotes so that
    grep patterns like "foo\\|bar" are not broken apart.
    """
    segments: list[str] = []
    current: list[str] = []
    in_single = False
    in_double = False
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if c == '\\' and not in_single and i + 1 < len(cmd):
            current.append(c)
            current.append(cmd[i + 1])
            i += 2
            continue
        if c == "'" and not in_double:
            in_single = not in_single
            current.append(c)
        elif c == '"' and not in_single:
            in_double = not in_double
            current.append(c)
        elif not in_single and not in_double:
            if c == '|' and i + 1 < len(cmd) and cmd[i + 1] == '|':
                segments.append(''.join(current))
                current = []
                i += 2
                continue
            elif c == '|':
                segments.append(''.join(current))
                current = []
            elif c == ';':
                segments.append(''.join(current))
                current = []
            elif c == '&' and i + 1 < len(cmd) and cmd[i + 1] == '&':
                segments.append(''.join(current))
                current = []
                i += 2
                continue
            else:
                current.append(c)
        else:
            current.append(c)
        i += 1
    segments.append(''.join(current))
    return segments


def _validate_command(cmd: str) -> str | None:
    """Validate a bash command. Returns error string if rejected, None if OK."""
    # Catch any cargo build invocation that isn't plain "cargo build" or "cargo build -p <crate>"
    cargo_match = re.match(r"^\s*cargo\s+build\b(.*)", cmd)
    if cargo_match:
        rest = cargo_match.group(1).strip()
        # Allow bare "cargo build" or "cargo build -p <crate>"
        if rest and not re.match(r"^-p\s+\S+$", rest):
            return (
                f"BLOCKED: 'cargo build {rest}' is not allowed. "
                "You can ONLY run 'cargo build' or 'cargo build -p <crate>'. "
                "No other flags or arguments are permitted."
            )
    blocked = BLOCKED_PATTERNS.search(cmd)
    if blocked:
        matched = blocked.group(0).strip()
        return (
            f"BLOCKED: '{matched}' is not allowed in commands. "
            f"Your full command was: {cmd}\n"
            "Hint: file mutations must use create_file/replace_in_file tools, not shell redirects. "
            "Use simple grep/sed/cat/cargo commands without shell tricks."
        )

    # Split on shell operators OUTSIDE quotes using shlex in posix mode
    # to find pipe/chain boundaries, then validate each segment's binary.
    segments = _shell_split_segments(cmd)
    for segment in segments:
        segment = segment.strip()
        if not segment:
            continue
        try:
            tokens = shlex.split(segment)
        except ValueError:
            return (
                f"BLOCKED: could not parse command segment: {segment}\n"
                f"Your full command was: {cmd}\n"
                "Hint: avoid complex quoting or escaping. Use simple single-purpose commands."
            )
        if not tokens:
            continue
        binary = os.path.basename(tokens[0])
        if binary not in ALLOWED_COMMANDS:
            return (
                f"BLOCKED: '{binary}' is not an allowed command. "
                f"Allowed commands: {', '.join(sorted(ALLOWED_COMMANDS))}\n"
                f"Your full command was: {cmd}"
            )
        if not tokens:
            continue
        binary = os.path.basename(tokens[0])
        if binary not in ALLOWED_COMMANDS:
            return f"Blocked: '{binary}' is not allowed. Use: {', '.join(sorted(ALLOWED_COMMANDS))}"

    return None


def _resolve(path: str) -> Path:
    """Resolve a relative path within PUMPKIN_DIR. Raises ValueError if it escapes."""
    resolved = (PUMPKIN_DIR / path).resolve()
    if not str(resolved).startswith(str(PUMPKIN_DIR.resolve())):
        raise ValueError(f"Path escapes Pumpkin directory: {path}")
    return resolved


async def _run(cmd: str, cwd: str | None = None, timeout: int = 30) -> str:
    """Run a shell command and return combined stdout+stderr."""
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        cwd=cwd or str(PUMPKIN_DIR),
        start_new_session=True,  # own process group so we can kill the whole tree
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        os.killpg(proc.pid, signal.SIGKILL)
        return (
            f"Command timed out after {timeout}s: {cmd}\n"
            f"Hint: scope searches to a specific directory instead of the whole repo. "
            f"E.g. grep -rn \"pattern\" pumpkin/src or pumpkin-world/src"
        )
    return stdout.decode(errors="replace")


def _truncate(result: str) -> str:
    """Truncate result if it exceeds MAX_RESULT_CHARS.

    Keeps the TAIL of the output so that cargo build errors/success
    messages (which appear at the end) are always visible to the model.
    """
    if len(result) <= MAX_RESULT_CHARS:
        return result
    return (
        f"[TRUNCATED — {len(result):,} chars total, showing last {MAX_RESULT_CHARS:,}]\n\n"
        + result[-MAX_RESULT_CHARS:]
    )


# ---------------------------------------------------------------------------
# Fuzzy matching for replace_in_file
# ---------------------------------------------------------------------------

def _find_all_exact(content: str, needle: str) -> list[tuple[int, int]]:
    """Find all exact substring occurrences of needle in content."""
    results = []
    start = 0
    while True:
        idx = content.find(needle, start)
        if idx == -1:
            break
        results.append((idx, idx + len(needle)))
        start = idx + 1
    return results


def _find_line_matches(
    content: str, needle: str, normalize
) -> list[tuple[int, int]]:
    """Find matches using line-by-line comparison with a normalization function.

    Returns list of (start, end) character positions in the original content.
    """
    file_lines = content.split("\n")
    needle_lines = needle.split("\n")
    n = len(needle_lines)

    if n == 0:
        return []

    needle_normalized = [normalize(line) for line in needle_lines]

    # Pre-compute line start positions
    line_starts: list[int] = []
    pos = 0
    for line in file_lines:
        line_starts.append(pos)
        pos += len(line) + 1  # +1 for \n

    matches = []
    for i in range(len(file_lines) - n + 1):
        window_normalized = [normalize(file_lines[i + j]) for j in range(n)]
        if window_normalized == needle_normalized:
            start = line_starts[i]
            end = line_starts[i + n - 1] + len(file_lines[i + n - 1])
            matches.append((start, end))

    return matches


def _find_match(content: str, old_string: str) -> tuple[int, int] | str:
    """Find old_string in content using a 3-strategy fuzzy matching pipeline.

    Returns (start, end) on unique match, or error string on failure.
    """
    # Strategy 1: Exact substring match
    matches = _find_all_exact(content, old_string)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        return (
            f"Ambiguous: found {len(matches)} exact matches. "
            f"Include more surrounding lines to disambiguate."
        )

    # Strategy 2: Line-trimmed (strip trailing whitespace per line)
    matches = _find_line_matches(content, old_string, str.rstrip)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        return (
            f"Ambiguous: found {len(matches)} matches after trimming trailing whitespace. "
            f"Include more surrounding lines to disambiguate."
        )

    # Strategy 3: Indentation-flexible (strip all leading/trailing whitespace)
    matches = _find_line_matches(content, old_string, str.strip)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        return (
            f"Ambiguous: found {len(matches)} matches after ignoring indentation. "
            f"Include more surrounding lines to disambiguate."
        )

    return "No match found. Re-read the file and copy the exact text you want to replace."


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def run_bash(command: str) -> str:
    """Run a validated bash command in the Pumpkin codebase directory."""
    error = _validate_command(command)
    if error:
        return error
    timeout = 12000 if command.strip().startswith("cargo") else 5
    result = await _run(command, timeout=timeout)
    return _truncate(result)


async def create_file(path: str, content: str) -> str:
    """Create a new file in the Pumpkin codebase. Fails if file already exists."""
    try:
        resolved = _resolve(path)
    except ValueError as e:
        return f"Error: {e}"
    if resolved.exists():
        return (
            f"Error: File '{path}' already exists. "
            f"Use replace_in_file to edit existing files."
        )
    os.makedirs(os.path.dirname(resolved), exist_ok=True)
    with open(resolved, "w") as f:
        f.write(content)
    return f"Created {path} ({len(content)} bytes)"


async def replace_in_file(path: str, old_string: str, new_string: str) -> str:
    """Replace old_string with new_string in an existing file."""
    try:
        resolved = _resolve(path)
    except ValueError as e:
        return f"Error: {e}"
    if not resolved.exists():
        return (
            f"Error: File '{path}' does not exist. "
            f"Use create_file to create new files."
        )

    content = resolved.read_text()
    result = _find_match(content, old_string)
    if isinstance(result, str):
        return f"Error: {result}"

    start, end = result
    new_content = content[:start] + new_string + content[end:]

    with open(resolved, "w") as f:
        f.write(new_content)

    return f"Replaced {end - start} chars with {len(new_string)} chars in {path}"
