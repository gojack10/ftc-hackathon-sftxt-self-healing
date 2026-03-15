# SiftText Self-Healing Agent

*Inspired by the Reflexion / RLM paper*

> **"The tree remembers what the agent forgot."**

An agent harness that wraps open-source LLMs with SiftText ideation trees to enable self-healing across sessions and extend less capable models to frontier LLM problem-solving levels. When an agent fails or hits a dead end, failures are encoded as warnings and ruled-out paths. The next session reads these and avoids repeating mistakes.

Demonstrated on a real Minecraft server bug (Pumpkin #1569: shulker box contents lost) using Qwen 3.5 397B on Chutes.ai (Bittensor Subnet 64, decentralized inference). Over 9 sessions and 18.2M tokens ($7.48 inferred from Chutes pricing), the agent progressively narrowed the root cause across 7 files. Kalibr provided observability via OpenTelemetry spans, capturing token I/O across 5,444 API calls. The tree serves as both self-healing memory and as an important audit trail for AI safety evaluation and studying how the problem was solved.

## The Problem

AI agents degrade over long context windows. Open-source models are especially vulnerable: they lose track of constraints, repeat dead-end approaches, and silently poison codebases with bad output that compounds over time. Most agent frameworks treat each session as stateless, so hard-won knowledge about what does and does not work is lost between runs.

For AI safety evaluation, this creates two problems:

1. **No observability.** When an agent modifies a codebase across many sessions, there is no audit trail of what decisions were made, what was tried and failed, or why a particular approach was chosen. You cannot evaluate what you cannot observe.

2. **No recurrence prevention.** A second agent (or the same agent in a new session) will repeat the same mistakes because it has no memory of what the first one learned. Failures are not just lost, they are actively repeated.

## The Solution

SiftText ideation trees give agents structured, persistent memory that survives across sessions. Each session reads the tree, works the problem, and writes back what it learned (including what failed and why). The tree acts like an immune system: the agent gets sick (fails), the tree remembers (encodes warnings and ruled-out paths), and future agents are immune (they read the tree and skip known dead ends).

This transforms the agent from a stateless tool into a self-healing system with full observability. And because the tree is a human-readable artifact, it doubles as an evaluation and audit framework that any reviewer (human or automated) can inspect after the fact to study how the problem was solved, where the model struggled, and what patterns led to breakthroughs.

## Architecture

The harness is a Python application with a modular pipeline:

```
┌──────────────────────────────────────────────────────────┐
│                     main.py (Harness Loop)                │
│                   probe → write back → repeat             │
│                                                           │
│  ┌──────────────┐  ┌──────────────┐  ┌────────────────┐  │
│  │  lib/probe.py │  │ lib/dispatch │  │ lib/sifttext   │  │
│  │  Single-phase │  │  Tool router │  │  Async MCP     │  │
│  │  probe loop   │──│  + code gate │──│  client for    │  │
│  │  w/ token     │  │              │  │  tree read/    │  │
│  │  guardrail    │  │              │  │  write ops     │  │
│  └──────────────┘  └──────────────┘  └────────────────┘  │
│          │                │                               │
│  ┌──────────────┐  ┌──────────────┐  ┌────────────────┐  │
│  │ lib/llm.py   │  │lib/codebase  │  │  lib/tui.py    │  │
│  │ OpenRouter /  │  │ Secure shell │  │  3-pane        │  │
│  │ Chutes.ai    │  │ + file ops   │  │  Textual UI    │  │
│  │ client init  │  │ in Pumpkin   │  │  (live view)   │  │
│  └──────────────┘  └──────────────┘  └────────────────┘  │
│                                                           │
│  ┌──────────────────────────────────────────────────────┐ │
│  │              lib/log.py + Kalibr OTEL                │ │
│  │         Token I/O telemetry across all calls         │ │
│  └──────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────┘
         │                    │                    │
         ▼                    ▼                    ▼
   ┌───────────┐     ┌──────────────┐     ┌──────────────┐
   │  Qwen 3.5 │     │   Pumpkin    │     │  SiftText    │
   │   397B    │     │  Codebase    │     │  Ideation    │
   │(Chutes.ai)│     │   (Rust)     │     │   Tree       │
   └───────────┘     └──────────────┘     └──────────────┘
```

### Core Components

**`main.py`** — The harness loop. Initializes the LLM client, loads the bug tree, and runs probe sessions in sequence. Each probe reads the tree, works the problem, writes back findings, and exits. The harness then launches the next probe.

**`lib/probe.py`** — Single-phase probe execution with a 50K token guardrail. When the agent exceeds the token budget, code tools (bash, file writes) are revoked but tree-write tools remain available. This forces the agent to document what it learned before exiting, even if it runs out of runway. The guardrail is what prevents context degradation from producing silent damage.

**`lib/dispatch.py`** — Routes tool calls to the appropriate handler. Three categories: tree operations (read/write via SiftText MCP), codebase operations (bash, create_file, replace_in_file), and control flow (request_human_test, signal_done). The `code_revoked` flag gates codebase tools when the token budget is exceeded.

**`lib/tools.py`** — OpenAI function calling schema. The agent has access to 14 tools across four categories:
- **Tree-read**: `get_outline`, `get_node`, `search` (navigate the ideation tree)
- **Tree-write**: `create_node`, `add_ruled_out`, `add_warning`, `crystallize_append`, `mark_resolved`, `mark_discarded` (encode findings, failures, and warnings)
- **Code**: `bash`, `create_file`, `replace_in_file` (modify the Pumpkin codebase, revocable)
- **Control**: `request_human_test`, `signal_done` (pause for human verification, exit)

**`lib/codebase.py`** — Secure shell execution scoped to the Pumpkin directory. Whitelisted commands only (cat, grep, cargo, git, etc). Destructive git operations are blocked. Output is truncated to prevent context overflow.

**`lib/sifttext.py`** — Async MCP client that connects to the SiftText API for all tree operations. Handles SSE streaming for real-time tree updates.

**`lib/tui.py`** — 3-pane Textual terminal interface for live observation. Panes: tree view (node hierarchy with live updates on tree writes), tool log (every tool call with arguments and results), and worker stream (agent reasoning in real time). Includes a token usage bar that shows proximity to the guardrail.

**`lib/llm.py`** — LLM client initialization via OpenRouter and Chutes.ai. Supports model selection via `models.toml` configuration. Kalibr instrumentation wraps all API calls for telemetry.

### Key Design Decisions

**Token guardrail with graceful degradation.** At 50K tokens, the agent loses code tools but keeps tree tools. This is the critical mechanism: instead of the agent silently degrading and producing bad output, it is forced to crystallize what it knows. The next session picks up from documented state, not from a corrupted context window.

**Single flat tool list with dispatch-level gating.** All 14 tools are always visible to the model (it can reason about them), but code tools return errors when revoked. This avoids confusing the model with a changing tool schema mid-session.

**Tree as the source of truth.** The agent does not maintain state in its context window. All persistent state lives in the SiftText tree. This means any model can pick up where any other model left off. Session 1 could be Qwen, session 5 could be a different model entirely. The tree is model-agnostic.

## AI Safety Evaluation Angle

Traditional AI safety evaluation focuses on catching intentionally malicious or deceptive agent behavior (agents deleting tests to fake passing, overwriting user intent). That matters. But there is another failure mode that is just as dangerous and far more common in practice: agents that produce subtly wrong output, degrade code quality over time, and leave no record of what they did or why. This is insidious, especially in enterprise settings, because the slop accumulates silently. The agent does not know it is producing garbage. The next agent has no idea the previous one left landmines. And it cascades: bad output compounds into more bad output until the codebase is poisoned and no one can trace where it went wrong. This is malignant behavior even though no agent intended it.

The tree provides four layers of evaluation capability:

**Observability.** Every agent decision is visible. You can see what the agent tried, what tools it called, what it ruled out, and why. This is not log parsing — it is structured, semantic documentation written by the agent itself.

**Audit trail.** A manager, security reviewer, or automated evaluation system can read the tree and understand exactly what happened across all 9 sessions. Each session node contains scope (what it set out to do), crystallization (what it actually did), warnings (gotchas for future sessions), and ruled-out paths (what failed and why).

**Recurrence prevention.** Encoded failures prevent future agents from repeating known mistakes. The system gets stronger from failure. This is antifragile by design: each failure makes the overall system more robust.

**Post-hoc analysis.** Researchers can study the tree after the fact to understand how the agent approached the problem, where it got stuck, what patterns led to breakthroughs, and how knowledge accumulated across sessions. The tree is a research artifact, not just a guardrail.

## Case Study: Pumpkin #1569 (Shulker Box Contents Lost)

Pumpkin is an open-source Minecraft server written in Rust. Issue #1569: shulker boxes (portable storage containers) lose their contents when broken and placed again. This bug touches 7 files across 3 crates (pumpkin-world, pumpkin-data, pumpkin-protocol) and involves:

- Data component struct implementation (ContainerImpl with NbtTag)
- Protocol codec serialization and deserialization (custom traits, not serde)
- Block entity lifecycle hooks (on_block_replaced, player_placed)
- Trait architecture extension (adding drop_stack to SimpleWorld trait)
- NBT compound format compatibility (manual field construction vs write_inventory_nbt)
- Block-to-item color mapping across 17 shulker box variants
- Async trait method signatures with lifetime constraints

This is a frontier-level problem: it requires maintaining a complex constraint web across a large Rust codebase, understanding how multiple subsystems interact, and making changes that are consistent across all of them.

### Self-Healing in Action

Five concrete examples of the tree enabling self-healing:

1. **Codec dead end avoided.** Session 2 tried `ItemStackSerializer::deserialize()` for the Container codec. Failed because the protocol uses custom `SerializeStruct`/`SeqAccess` traits, not serde directly. Ruled out and warned. Session 3 implemented it manually using `seq.next_element` without wasting time retrying the dead end.

2. **Trait architecture discovery propagated.** Session 5 discovered `drop_stack` only exists on the concrete `World` type, not on the `SimpleWorld` trait. Warning encoded: "Must add `fn drop_stack` to SimpleWorld trait to allow on_block_replaced to drop a shulker box item." Sessions 6 and 7 knew to add it to the trait first.

3. **PlacedArgs dead end avoided.** Session 6 tried the `placed()` callback to restore inventory when a shulker box is placed. Discovered `PlacedArgs` has no player reference (only world, block, state_id, position). Ruled out. Session 7 correctly used `player_placed()` (which has `PlayerPlacedArgs` with a player field) on the first try.

4. **Cross-session bug catch.** Session 7 wrote `world.get_block(&position)` in `on_block_replaced` to determine which color shulker box to drop. Session 9 discovered that `on_block_replaced` is called AFTER the block is already replaced in the chunk, so `get_block()` returns air, not the shulker box. The agent modified the entire trait signature to pass `old_block_state_id` as a parameter. One session's subtle bug was caught and fixed by a later session because the tree preserved the full context.

5. **Uncommitted work recovered.** Session 7 hit the 50K token guardrail before it could run `git commit`. Warning encoded: "Files are modified but NOT committed. The git commit command was blocked by the token guardrail." Session 8 came in and immediately committed all 7 modified files before doing anything else.

## Numbers

| Metric | Value |
|--------|-------|
| Total sessions | 9 |
| Tokens processed | 18.2M |
| Cost (Chutes.ai / Bittensor) | $7.48 |
| API calls (via Kalibr telemetry) | 5,444 |
| Files modified | 7 across 3 Rust crates |
| Self-healing moments | 5 documented |
| Model | Qwen 3.5 397B |
| Inference provider | Chutes.ai (Bittensor Subnet 64) |
| Token guardrail | 50K per session |

## Tech Stack

- **Model**: Qwen 3.5 397B (open-source, 397 billion parameters)
- **Inference**: Chutes.ai (Bittensor Subnet 64, decentralized GPU network)
- **Memory**: SiftText ideation trees (structured persistent context via MCP)
- **Observability**: Kalibr (OpenTelemetry spans, token I/O tracking, cost inference)
- **TUI**: Textual (3-pane terminal interface with live agent observation)
- **Target codebase**: Pumpkin (open-source Minecraft server, Rust)
- **Language**: Python 3.12

## Why This Matters

No agent can handle an 18 million token problem. The maximum context window most models even offer is 1 million tokens, and open-source models start degrading at around 100K. This bug required the agent to map out an entire constraint web across a large Rust codebase, touching 7 files across 3 crates with interacting serialization, trait architecture, and lifecycle hook systems. That is not a one-shot problem. It is not even a ten-shot problem.

The self-healing harness solved it in approximately 30 minutes of total runtime (including Rust build times on a low-spec server) across 9 sessions, for $7.48. Each session stayed within its 50K token budget, documented what it learned, and handed off to the next one. The tree turned a problem that is fundamentally impossible for any single agent session into something a cheap open-source model could handle incrementally.

Most agent systems throw compute at problems. Bigger models, longer context windows, more retries. This approach is different: it makes a $7.48 open-source model viable on problems that would normally require frontier models, by giving it structured memory that compounds across sessions.

Open-source models crumble on complex constraint webs. But the tree makes them viable. Self-healing turns cheap inference into a real alternative to frontier models.

The tree is both a guardrail, an evaluation artifact, an audit trail, and institutional knowledge that any team member (human or AI) can read to understand what happened and why. For AI safety, this is the difference between "the agent did something" and "here is exactly what the agent did, what it tried, what it rejected, and why."

## Built During

Funding the Commons Hackathon (March 14-15, 2026)
