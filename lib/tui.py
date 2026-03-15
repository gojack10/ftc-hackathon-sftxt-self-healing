"""TUI shell — 3-pane Textual interface for the self-healing agent harness.

Implements tasks #12-14 from the Implementation Roadmap:
  - 3-pane grid layout (tree, tools, worker)
  - Design tokens (backgrounds, text, status colors)
  - Phase transitions (pane-local status updates, color cascade)
"""

from __future__ import annotations

import asyncio

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static, RichLog, Input

from lib.config import BUG_ROOT_NODE_ID, BUG_TREE_ID
from lib.llm import get_client, get_model
from lib.log import log_event, log_info
from lib.probe import ProbeResult, run_probe
from lib.sifttext import SiftTextClient

# ── Constants ────────────────────────────────────────────────────────────────

MAX_PROBES = 0  # 0 = unlimited

# Agent-facing tree-write tool names that should trigger a tree refresh
_TREE_WRITE_TOOLS = frozenset({
    "create_node", "add_ruled_out", "add_warning",
    "crystallize_append", "mark_resolved", "mark_discarded",
})

LOGO = """\
╔═══════════════════════════════════════════════╗
║                                               ║
║   ███████ ██ ███████ ████████                 ║
║   ██      ██ ██         ██                    ║
║   ███████ ██ █████      ██    SELF─HEALING    ║
║        ██ ██ ██         ██    AGENT HARNESS   ║
║   ███████ ██ ██         ██                    ║
║                                               ║
╚═══════════════════════════════════════════════╝"""

LOGO_COLLAPSED = "SIFTTEXT — SELF-HEALING AGENT"

# Design tokens — SUPERHOT TTY palette (ANSI 8-color safe)
C_WHITE = "#ffffff"
C_GREEN = "#6b9b7a"
C_AMBER = "#b8853d"
C_RED   = "#b85450"


# ── Pane Widgets ─────────────────────────────────────────────────────────────


class PaneHeader(Static):
    """Elevated status line at the top of a pane."""


class TreePane(Vertical):
    """Top-left: collapsing logo, bug tree outline, stats pinned at bottom."""

    can_focus = False
    can_focus_children = False

    def compose(self) -> ComposeResult:
        yield Static(LOGO, id="logo")
        yield RichLog(id="tree-log", wrap=True, markup=True)


class TokenBar(Static):
    """Persistent single-line token usage bar."""

    def __init__(self, budget: int = 0, **kwargs):
        if budget > 0:
            bar = "░" * 20
            initial = Text(f"[{bar}] 0 / {budget:,}", style=C_WHITE)
        else:
            initial = Text("tokens: 0", style=C_WHITE)
        super().__init__(initial, markup=False, **kwargs)
        self._budget = budget
        self._used = 0

    def set_tokens(self, used: int) -> None:
        self._used = used
        self._render_bar()

    def _render_bar(self) -> None:
        width = 20
        if self._budget > 0:
            ratio = min(self._used / self._budget, 1.0)
            filled = int(ratio * width)
            bar = "█" * filled + "░" * (width - filled)

            if ratio >= 0.9:
                color = C_RED
            elif ratio >= 0.7:
                color = C_AMBER
            else:
                color = C_WHITE

            label = f"{self._used:,} / {self._budget:,}"
            self.update(Text(f"[{bar}] {label}", style=color))
        else:
            self.update(Text(f"tokens: {self._used:,}", style=C_WHITE))


class ToolPane(Vertical):
    """Bottom-left: tool call cards, build fail/pass cards."""

    can_focus = False
    can_focus_children = False

    def compose(self) -> ComposeResult:
        yield PaneHeader("TOOLS", id="tool-header")
        yield RichLog(id="tool-log", wrap=True, markup=True)


class WorkerPane(Vertical):
    """Bottom-right: probe agent stream + input (/kill, smoke test)."""

    PROBE_BUDGET = 40_000

    def compose(self) -> ComposeResult:
        yield PaneHeader("PROBE — IDLE", id="worker-header")
        yield RichLog(id="worker-log", wrap=True, markup=True)
        yield TokenBar(budget=self.PROBE_BUDGET, id="worker-tokens")
        yield Input(placeholder="/kill", id="worker-input")


# ── Main App ─────────────────────────────────────────────────────────────────


class HarnessApp(App):
    """3-pane TUI for the self-healing agent harness."""

    ACCENT_COLOR = "#ffffff"
    SHOW_FOOTER = False

    CSS = """
    Screen {
        background: #000000;
    }

    /* Kill scrollbars globally — panes auto-scroll via RichLog */
    * {
        scrollbar-size: 0 0;
    }

    /* Remove focus border from everything by default */
    *:focus {
        border: solid #ffffff;
    }

    /* Only ToolPane gets a visible focus-within indicator */
    ToolPane:focus-within {
        border: solid #ffffff;
    }

    /* Non-interactive panes keep their static border, no focus change */
    TreePane {
        border: solid #ffffff;
    }
    TreePane:focus-within {
        border: solid #ffffff;
    }

    #main-grid {
        width: 100%;
        height: 100%;
    }

    #left-col, #right-col {
        width: 1fr;
        height: 100%;
    }

    TreePane, ToolPane, WorkerPane {
        height: 1fr;
        background: #000000;
        border: solid #ffffff;
        padding: 0 1;
    }

    PaneHeader {
        height: 1;
        background: #000000;
        color: #ffffff;
        text-style: bold;
        padding: 0 1;
        width: 100%;
    }

    Static {
        background: #000000;
    }

    #logo {
        color: #ffffff;
        height: auto;
        max-height: 11;
    }

    RichLog {
        height: 1fr;
        background: #000000;
        color: #ffffff;
    }

    /* Input: no border box, just cursor */
    #worker-input {
        height: auto;
        background: #000000;
        color: #ffffff;
        border: none;
    }

    #worker-input:focus {
        border: none;
    }

    TokenBar {
        height: 1;
        background: #000000;
        color: #ffffff;
        padding: 0 1;
    }
    """

    BINDINGS = [("ctrl+q", "quit", "Quit")]

    def __init__(self, max_probes: int = MAX_PROBES):
        super().__init__()
        self.max_probes = max_probes
        self._kill_event: asyncio.Event | None = None
        self._human_input_queue: asyncio.Queue | None = None
        self._probe_count = 0
        self._sifttext: SiftTextClient | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="main-grid"):
            with Vertical(id="left-col"):
                yield TreePane()
                yield ToolPane()
            with Vertical(id="right-col"):
                yield WorkerPane()

    def on_mount(self) -> None:
        self.query_one("#worker-input", Input).focus()
        self.run_worker(self._run_harness(), exclusive=True)

    # ── Input handling ───────────────────────────────────────────────────

    def on_input_submitted(self, event: Input.Submitted) -> None:
        cmd = event.value.strip()
        event.input.value = ""
        if not cmd:
            return

        wlog = self.query_one("#worker-log", RichLog)

        if cmd == "/kill":
            if self._kill_event:
                self._kill_event.set()
                wlog.write(Text("/kill — stopping probe", style=f"bold {C_AMBER}"))
        elif cmd == "/tree":
            self.run_worker(self._cmd_refresh_tree())
        else:
            # Freeform input — if agent is waiting for human test, feed it
            wlog.write(Text(f"operator: {cmd}", style=C_WHITE))
            if self._human_input_queue:
                self._human_input_queue.put_nowait(cmd)

    # ── Harness loop ─────────────────────────────────────────────────────

    async def _run_harness(self) -> None:
        wlog = self.query_one("#worker-log", RichLog)

        if not BUG_TREE_ID or not BUG_ROOT_NODE_ID:
            wlog.write(
                Text("Set BUG_TREE_ID and BUG_ROOT_NODE_ID in .env", style=f"bold {C_RED}")
            )
            return

        probe_llm = get_client("probe")
        probe_model = get_model("probe")
        sifttext = SiftTextClient(tree_scope=BUG_TREE_ID)
        self._sifttext = sifttext
        log_info("harness", f"started (tui) tree={BUG_TREE_ID} root={BUG_ROOT_NODE_ID} probe={probe_model}")

        try:
            await self._refresh_tree(sifttext)

            probe_num = 0
            while self.max_probes == 0 or probe_num < self.max_probes:
                probe_num += 1
                self._probe_count = probe_num
                log_info("harness", f"=== Probe {probe_num} ===")

                # Collapse logo after first probe starts
                if probe_num == 1:
                    self.query_one("#logo", Static).update(
                        Text(LOGO_COLLAPSED, style=f"bold {C_WHITE}")
                    )

                # ── Probe ─────────────────────────────────────────────
                kill_event = asyncio.Event()
                self._kill_event = kill_event
                human_q: asyncio.Queue = asyncio.Queue()
                self._human_input_queue = human_q

                self._set_header("worker-header", f"PROBE {probe_num} — WORK", C_WHITE)
                wlog.clear()
                self.query_one("#tool-log", RichLog).clear()
                self.query_one("#worker-tokens", TokenBar).set_tokens(0)

                result: ProbeResult = await run_probe(
                    llm=probe_llm,
                    model=probe_model,
                    sifttext=sifttext,
                    parent_id=BUG_ROOT_NODE_ID,
                    sifttext_tree_id=BUG_TREE_ID,
                    probe_num=probe_num,
                    kill_event=kill_event,
                    on_event=self._ev_probe,
                    human_input_queue=human_q,
                )

                self._kill_event = None
                self._human_input_queue = None

                # Refresh tree + show receipt
                log_info("harness", f"probe {probe_num} complete — node={result.probe_node_id}")
                await self._refresh_tree(sifttext)
                self._write_receipt(probe_num, result)

                self._set_header(
                    "worker-header", f"PROBE {probe_num} — DONE", C_WHITE
                )

            wlog.write(
                Text(f"Reached max probes ({self.max_probes})", style=f"bold {C_AMBER}")
            )

        except Exception as exc:
            wlog.write(Text(f"Error: {exc}", style=f"bold {C_RED}"))

        finally:
            self._sifttext = None
            await sifttext.close()

    # ── Event callbacks ──────────────────────────────────────────────────

    async def _ev_probe(self, event: str, data: dict) -> None:
        log_event("probe", event, data)
        wlog = self.query_one("#worker-log", RichLog)
        tlog = self.query_one("#tool-log", RichLog)

        match event:
            case "guardrail":
                wlog.write(Text(
                    f"── CODE TOOLS REVOKED ({data['prompt_tokens']:,} tokens) ──",
                    style=f"bold {C_AMBER}",
                ))
                self._set_header(
                    "worker-header",
                    f"PROBE {self._probe_count} — TREE ONLY",
                    C_AMBER,
                )

            case "tool_call":
                name = data["name"]
                self._set_header("tool-header", f"-> {name}", C_WHITE)
                tlog.write(
                    Text(f"-> {name}({_short_args(data['args'])})", style=C_WHITE)
                )

            case "tool_result":
                name = data["name"]
                result = data["result"]
                is_build = name == "bash" and "cargo build" in data.get("args", {}).get("command", "")
                if is_build:
                    lower = result.lower()
                    passed = ("finished" in lower or "compiling" in lower) and "error[" not in lower
                    self._write_build_card(name, result, passed)
                else:
                    preview = result[:120].replace("\n", " ")
                    tlog.write(Text(f"  <- {preview}", style=C_WHITE))

                # Refresh tree after SiftText write operations
                if name in _TREE_WRITE_TOOLS and self._sifttext:
                    await self._refresh_tree(self._sifttext)

            case "reasoning":
                if data.get("content"):
                    for line in data["content"].split("\n"):
                        wlog.write(Text(line, style="dim"))

            case "assistant":
                if data.get("content"):
                    wlog.write(Text(data["content"], style=C_WHITE))

            case "terminal":
                et = data["event_type"]
                color = (
                    C_GREEN if "pass" in et
                    else C_RED if "fail" in et
                    else C_AMBER
                )
                wlog.write(Text(f"\nTERMINAL: {et}", style=f"bold {color}"))
                self._set_header(
                    "worker-header",
                    f"PROBE {self._probe_count} — {et.upper()}",
                    color,
                )

            case "tokens":
                self.query_one("#worker-tokens", TokenBar).set_tokens(
                    data["total_tokens"]
                )

            case "smoketest":
                msg = data.get("message", "Test required")
                wlog.write(Text("", style=C_WHITE))
                wlog.write(Text("━" * 50, style=f"bold {C_AMBER}"))
                wlog.write(Text("  HUMAN TEST REQUESTED", style=f"bold {C_AMBER}"))
                wlog.write(Text("━" * 50, style=f"bold {C_AMBER}"))
                wlog.write(Text(msg, style=C_WHITE))
                wlog.write(Text("", style=C_WHITE))
                wlog.write(Text(
                    "Type your test results below and press Enter.",
                    style=f"dim",
                ))
                self._set_header(
                    "worker-header",
                    f"PROBE {self._probe_count} — WAITING FOR HUMAN",
                    C_AMBER,
                )

            case "done":
                nid = data.get("probe_node_id") or "unknown"
                wlog.write(Text(f"Documented -> {nid[:8]}...", style=C_WHITE))

    # ── UI helpers ───────────────────────────────────────────────────────

    def _set_header(self, widget_id: str, text: str, color: str) -> None:
        self.query_one(f"#{widget_id}", PaneHeader).update(
            Text(text, style=f"bold {color}")
        )

    def _write_build_card(self, name: str, output: str, passed: bool) -> None:
        """Box-drawing card for build results. Red border on fail."""
        tlog = self.query_one("#tool-log", RichLog)
        label = "BUILD PASS" if passed else "BUILD FAIL"
        c = C_GREEN if passed else C_RED

        lines = output.strip().split("\n")[:8]
        w = min(max((len(l) for l in lines), default=30), 50)

        top = f"┌── {name} {'─' * max(1, w - len(name) - 6)} {label} ──┐"
        bot = f"└{'─' * (len(top) - 2)}┘"

        tlog.write(Text(top, style=f"bold {c}"))
        for line in lines:
            tlog.write(Text(f"│ {line[:w]}", style=c))
        tlog.write(Text(bot, style=f"bold {c}"))

    def _write_receipt(self, probe_num: int, result: ProbeResult) -> None:
        """Post-probe receipt — stays visible between probes."""
        wlog = self.query_one("#worker-log", RichLog)
        nid = result.probe_node_id or "unknown"

        wlog.write(Text(""))
        wlog.write(Text(f"PROBE {probe_num} — COMPLETE", style=f"bold {C_WHITE}"))
        wlog.write(Text("─" * 40, style=C_WHITE))
        wlog.write(Text(f"Node: {nid[:8]}...", style=C_WHITE))
        wlog.write(Text("─" * 40, style=C_WHITE))

    async def _refresh_tree(self, sifttext: SiftTextClient) -> None:
        """Reload tree outline from SiftText and update the display."""
        try:
            outline = await sifttext.get_outline(BUG_TREE_ID, max_depth=10)
            tlog = self.query_one("#tree-log", RichLog)
            tlog.clear()

            for line in outline.split("\n"):
                if "[*]" in line:
                    color = C_GREEN
                elif "[!]" in line:
                    color = C_RED
                elif "[x]" in line:
                    color = C_RED
                elif "[ ]" in line:
                    color = "dim"
                else:
                    color = C_WHITE
                tlog.write(Text(line, style=color))

        except Exception:
            pass  # tree refresh is best-effort

    async def _cmd_refresh_tree(self) -> None:
        """Manual /tree command — creates a temporary client."""
        sifttext = SiftTextClient(tree_scope=BUG_TREE_ID)
        try:
            await self._refresh_tree(sifttext)
        finally:
            await sifttext.close()


# ── Utilities ────────────────────────────────────────────────────────────────


def _short_args(args: dict) -> str:
    """Compact repr of tool args for display."""
    parts = []
    for k, v in args.items():
        s = str(v)
        if len(s) > 40:
            s = s[:37] + "..."
        parts.append(f"{k}={s}")
    return ", ".join(parts)


def run_tui(max_probes: int = MAX_PROBES) -> None:
    """Launch the TUI."""
    app = HarnessApp(max_probes=max_probes)
    app.run()
