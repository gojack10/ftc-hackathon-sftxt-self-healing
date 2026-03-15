"""Harness main loop — probe → repeat."""

import asyncio
import os
import signal
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel

from lib.config import BUG_ROOT_NODE_ID, BUG_TREE_ID
from lib.llm import get_client, get_model
from lib.log import log_event, log_info
from lib.probe import ProbeResult, run_probe
from lib.sifttext import SiftTextClient

PIDFILE = Path(__file__).parent / "logs" / "harness.pid"

console = Console()


async def probe_event(event: str, data: dict) -> None:
    """Headless console output for probe events."""
    log_event("probe", event, data)
    match event:
        case "guardrail":
            console.print(f"\n[bold yellow]── CODE TOOLS REVOKED ({data['prompt_tokens']:,} tokens) ──[/bold yellow]")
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
        case "smoketest":
            console.print(f"\n[bold yellow]{'━' * 50}[/bold yellow]")
            console.print(f"[bold yellow]  HUMAN TEST REQUESTED[/bold yellow]")
            console.print(f"[bold yellow]{'━' * 50}[/bold yellow]")
            console.print(f"  {data.get('message', 'Test required')}")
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
    """Main loop: probe → repeat until resolved."""
    if not BUG_TREE_ID or not BUG_ROOT_NODE_ID:
        console.print("[red]Set BUG_TREE_ID and BUG_ROOT_NODE_ID in .env[/red]")
        sys.exit(1)

    # Become process group leader so killing us kills all children (cargo, rustc, etc.)
    os.setpgrp()

    # Write pidfile so external agents can send SIGTERM to stop gracefully
    PIDFILE.parent.mkdir(exist_ok=True)
    PIDFILE.write_text(str(os.getpid()))

    def _kill_group() -> None:
        """Kill our entire process group on exit."""
        try:
            os.killpg(0, signal.SIGKILL)
        except OSError:
            pass

    # SIGTERM → graceful stop, SIGINT (Ctrl+C) → instant kill
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    loop.add_signal_handler(signal.SIGINT, _kill_group)

    probe_model = get_model("probe")

    console.print(Panel(
        f"Tree: {BUG_TREE_ID}\nRoot: {BUG_ROOT_NODE_ID}\n"
        f"Probe: {probe_model}",
        title="[bold]FtC Agent Harness[/bold]",
        border_style="bright_white",
    ))
    log_info("harness", f"started pid={os.getpid()} tree={BUG_TREE_ID} root={BUG_ROOT_NODE_ID} probe={probe_model}")

    probe_llm = get_client("probe")
    sifttext = SiftTextClient(tree_scope=BUG_TREE_ID)

    try:
        probe_num = 0
        while not stop.is_set():
            probe_num += 1
            human_q: asyncio.Queue = asyncio.Queue()
            # --- Probe phase ---
            console.print(f"\n[bold cyan]Launching probe {probe_num}…[/bold cyan]")
            result: ProbeResult = await run_probe(
                llm=probe_llm,
                model=probe_model,
                sifttext=sifttext,
                parent_id=BUG_ROOT_NODE_ID,
                sifttext_tree_id=BUG_TREE_ID,
                probe_num=probe_num,
                kill_event=stop,
                on_event=probe_event,
                human_input_queue=human_q,
            )

            # --- Check termination ---
            log_info("harness", f"probe {probe_num} complete — node={result.probe_node_id}")

            console.print(f"\n[dim]Probe complete. Cycling…[/dim]\n")

        if stop.is_set():
            log_info("harness", "stopped by signal")
            console.print("\n[bold yellow]Harness stopped by signal.[/bold yellow]")

    finally:
        await sifttext.close()
        PIDFILE.unlink(missing_ok=True)
        _kill_group()


def main() -> None:
    if "--tui" in sys.argv:
        from lib.tui import run_tui
        run_tui()
    else:
        asyncio.run(harness())


if __name__ == "__main__":
    main()
