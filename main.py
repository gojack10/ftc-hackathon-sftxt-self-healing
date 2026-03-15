"""Harness main loop — overseer → probe → document → repeat."""

import asyncio
import os
import signal
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from lib.config import BUG_ROOT_NODE_ID, BUG_TREE_ID
from lib.llm import get_chutes_client
from lib.log import log_event, log_info
from lib.overseer import run_overseer
from lib.probe import ProbeResult, run_probe
from lib.sifttext import SiftTextClient

PIDFILE = Path(__file__).parent / "logs" / "harness.pid"

console = Console()

# Model used for all agents — same model every probe
MODEL = "openai/gpt-oss-120b-TEE"
MAX_PROBES = 0  # 0 = unlimited


async def overseer_event(event: str, data: dict) -> None:
    """Headless console output for overseer events."""
    log_event("overseer", event, data)
    match event:
        case "tool_call":
            console.print(f"  [dim]overseer → {data['name']}({_short_args(data['args'])})[/dim]")
        case "tool_result":
            preview = data["result"][:120].replace("\n", " ")
            console.print(f"  [dim]  ← {preview}[/dim]")
        case "tokens":
            console.print(f"  [dim]context: {data['prompt_tokens']}p + {data['completion_tokens']}c[/dim]")
        case "briefing":
            console.print(Panel(data["content"][:600], title="[bold blue]Overseer Briefing[/bold blue]", border_style="blue"))


async def probe_event(event: str, data: dict) -> None:
    """Headless console output for probe events."""
    log_event("probe", event, data)
    match event:
        case "phase":
            phase = data["phase"]
            color = "cyan" if phase == "work" else "yellow"
            console.print(f"\n[bold {color}]── Phase: {phase.upper()} ──[/bold {color}]")
        case "tool_call":
            console.print(f"  [dim]probe → {data['name']}({_short_args(data['args'])})[/dim]")
        case "tool_result":
            name = data["name"]
            result = data["result"]
            is_build = name == "bash" and "cargo build" in data.get("args", {}).get("command", "")
            if is_build:
                color = "green" if "Finished" in result else "red"
                console.print(f"  [{color}]{result[:200]}[/{color}]")
            else:
                preview = result[:120].replace("\n", " ")
                console.print(f"  [dim]  ← {preview}[/dim]")
        case "assistant":
            if data["content"]:
                console.print(f"  [italic]{data['content'][:200]}[/italic]")
        case "terminal":
            et = data["event_type"]
            color = "green" if "pass" in et else "red" if "fail" in et else "yellow"
            console.print(f"\n[bold {color}]TERMINAL: {et}[/bold {color}]")
        case "tokens":
            console.print(f"  [dim]context: {data['prompt_tokens']}p + {data['completion_tokens']}c[/dim]")
        case "done":
            nid = data.get("probe_node_id") or "unknown"
            console.print(f"  [dim]Documented as node {nid[:8]}…[/dim]")


def _short_args(args: dict) -> str:
    """Compact repr of tool args for display."""
    parts = []
    for k, v in args.items():
        s = str(v)
        if len(s) > 40:
            s = s[:37] + "…"
        parts.append(f"{k}={s}")
    return ", ".join(parts)


async def harness() -> None:
    """Main loop: overseer → probe → document → repeat until resolved."""
    if not BUG_TREE_ID or not BUG_ROOT_NODE_ID:
        console.print("[red]Set BUG_TREE_ID and BUG_ROOT_NODE_ID in .env[/red]")
        sys.exit(1)

    # Write pidfile so external agents can send SIGTERM to stop gracefully
    PIDFILE.parent.mkdir(exist_ok=True)
    PIDFILE.write_text(str(os.getpid()))

    # SIGTERM → cancel the running loop gracefully
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    loop.add_signal_handler(signal.SIGINT, stop.set)

    console.print(Panel(
        f"Tree: {BUG_TREE_ID}\nRoot: {BUG_ROOT_NODE_ID}\nModel: {MODEL}",
        title="[bold]FtC Agent Harness[/bold]",
        border_style="bright_white",
    ))
    log_info("harness", f"started pid={os.getpid()} tree={BUG_TREE_ID} root={BUG_ROOT_NODE_ID} model={MODEL}")

    llm = get_chutes_client()
    sifttext = SiftTextClient(tree_scope=BUG_TREE_ID)

    try:
        probe_num = 0
        while not stop.is_set():
            probe_num += 1
            console.rule(f"[bold purple]Probe {probe_num}[/bold purple]")
            log_info("harness", f"=== Probe {probe_num} ===")

            # --- Overseer phase ---
            console.print("\n[bold purple]Overseer analyzing tree…[/bold purple]")
            briefing = await run_overseer(
                llm=llm,
                model=MODEL,
                sifttext=sifttext,
                tree_id=BUG_TREE_ID,
                on_event=overseer_event,
            )

            if not briefing.strip():
                log_info("harness", "empty briefing — retrying")
                console.print("[yellow]Overseer returned empty briefing. Retrying…[/yellow]")
                continue

            # --- Probe phase ---
            console.print(f"\n[bold cyan]Launching probe {probe_num}…[/bold cyan]")
            result: ProbeResult = await run_probe(
                llm=llm,
                model=MODEL,
                sifttext=sifttext,
                context=briefing,
                parent_id=BUG_ROOT_NODE_ID,
                probe_number=probe_num,
                kill_event=stop,
                on_event=probe_event,
            )

            # --- Check termination ---
            log_info("harness", f"probe {probe_num} complete — terminal={result.terminal_event.event_type}")
            if result.terminal_event.event_type == "build_pass" and result.probe_node_id:
                console.print(
                    f"\n[bold green]Build passed on probe {probe_num}. "
                    f"Smoke test the server, then check the tree.[/bold green]"
                )
                # Don't auto-stop — the next overseer will see the resolved node
                # and either confirm or continue investigating.

            console.print(f"\n[dim]Probe {probe_num} complete. Cycling to overseer…[/dim]\n")

        if stop.is_set():
            log_info("harness", "stopped by signal")
            console.print("\n[bold yellow]Harness stopped by signal.[/bold yellow]")

    finally:
        await sifttext.close()
        PIDFILE.unlink(missing_ok=True)


def main() -> None:
    if "--tui" in sys.argv:
        from lib.tui import run_tui
        run_tui()
    else:
        asyncio.run(harness())


if __name__ == "__main__":
    main()
