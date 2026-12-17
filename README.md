# deepfall

**Voice and screen agent for macOS. DeepSeek plans, Cloudflare Clef decides.**

`deepfall` is a small, prompt-first clone of the [Freefall](https://github.com/walidboulanouar/freefall) idea built around two other models:

- **Planner — DeepSeek** (`deepseek-flash`, vision-capable, streaming). Sees the screenshot + accessibility tree, writes one command per line, and acts line by line while it is still streaming.
- **Decider — Cloudflare decision models** (`clef-2` by default). Answers small typed questions ("may I press this?", "is the goal met?") with probabilities instead of prose, so the big model only plans.

Everything runs locally on your Mac. No keys are written to disk; they are read from the environment.

```
   screen ──▶ frame ──▶ DeepSeek (planner, streaming)
                          │
                          ▼  one command per line
                        grammar (strict, prose is skipped)
                          │
                          ▼
                        safety gate (rules ─▶ Clef/Jev ─▶ you)
                          │
                          ▼
                        executor ──▶ macOS (Quartz / CGEvent / Accessibility)
```

## Install

macOS 14+ (Apple silicon or Intel) with Python 3.11+.

```bash
# with uv (recommended)
uv sync --extra macos            # runtime + pointer/keyboard/accessibility support
uv run deepfall demo             # offline demo, no keys needed

# or pip
python3 -m pip install "deepfall[macos] @ git+https://github.com/alien177122/deepfall"
```

Grant **Screen Recording** (for screenshots) and **Accessibility** (for clicks, keys, element refs) to your terminal app in *System Settings → Privacy & Security*. `deepfall doctor` checks both.

## Quickstart

```bash
# 1. Offline demo: synthetic screen, scripted planner, local decider, dry-run.
#    Shows the full loop: streaming commands, grammar, gate, ink, session log.
deepfall demo

# 2. Check what is available and what is missing.
deepfall doctor

# 3. Dry-run a real goal (DeepSeek plans; nothing touches your Mac).
export DEEPSEEK_API_KEY=sk-...
deepfall run --mode dry-run "Open Safari and show me the weather forecast for Astana"

# 4. Let it drive.
deepfall run --mode drive "In Notes create a note titled Groceries with milk and bread"
```

### Keys

| Variable | Needed for | Where to get it |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | the planner (`deepseek:deepseek-flash`) | <https://platform.deepseek.com/api_keys> |
| `CLOUDFLARE_ACCOUNT_ID` | Cloudflare decider | Cloudflare dashboard |
| `CLOUDFLARE_API_TOKEN` | Cloudflare decider | API token with **Workers AI: Read** |
| `CLOUDFLARE_GATEWAY_ID` | optional AI Gateway routing (Jev, logs, cache) | AI Gateway settings |
| `DEEPFALL_DECIDER` | override the default decider (`clef-2`, `jev`, `local`, …) | — |

No Cloudflare account? `--decider local` (the default when credentials are missing) still gives you the static safety gate and deterministic keyword rules. No DeepSeek key? `deepfall demo` uses a scripted planner.

## CLI

```
deepfall run GOAL...        run a goal
deepfall demo               offline demo: scripted planner, local decider, synthetic screen
deepfall doctor [--live]    check permissions, dependencies and API keys (--live calls the APIs once)
deepfall decide ...         ask the decision model one typed question
deepfall commands           print the command grammar the planner sees
```

Useful `run` flags:

| Flag | Default | Meaning |
| --- | --- | --- |
| `--mode dry-run\|background\|drive\|guide` | `dry-run` | `dry-run`: simulate everything; `guide`: annotate the screen with ink only; `background`: act without moving your cursor visibly where possible; `drive`: full pointer + keyboard control |
| `--provider deepseek:deepseek-flash` | `deepseek:deepseek-flash` | planner; also `openai:*`, `openrouter:*`, or `ollama:model` for a local OpenAI-compatible server |
| `--decider auto\|clef-2\|clef\|clef-flash\|clef-omni\|jev\|jev-1.14\|local\|off` | `auto` | decision model; `auto` picks `clef-2` when Cloudflare credentials exist, else `local` |
| `--thinking off\|low\|medium\|high` | `off` | DeepSeek thinking mode (`deepseek-flash` runs with thinking disabled by default for latency) |
| `--paranoid` | off | ask the decider about every non-trivial action, not only medium/high risk |
| `--yes` | off | confirm risky actions automatically (no keyboard prompt) |
| `--speak` | off | read `say` lines aloud with macOS `say` |
| `--max-steps N` / `--max-seconds S` | `8` / `180` | loop budget |
| `--no-ax` / `--no-instant` | off | disable accessibility refs / disable instant local shortcuts |
| `--verbose` | off | print planning details |

### Decision models

`deepfall decide` exposes the decider directly, which is handy for testing prompts:

```bash
deepfall decide --decider local --type noul \
  --instructions "Is the text polite?" \
  --state "The user said: please and thank you."

deepfall decide --decider clef-2 --type choice --name team \
  --instructions "Which team should handle this invoice?" \
  --criteria billing="Invoices and payments" support="Customer questions" \
  --state "Invoice #1042 is overdue for Acme Corp"
```

Question types: `noul` (true/false probability), `choice` (one of the criteria), `score` (ordered criteria). Clef models (`@cf/cloudflare/clef*`) are called directly on Workers AI; `jev` / `jev-1.14` (`typesafe/jev`) go through the universal `/ai/run` endpoint and optionally an AI Gateway (`CLOUDFLARE_GATEWAY_ID`).

Inside the agent loop the decider is asked two things:

1. **confirm** — should this medium/high-risk action be allowed? (`noul`, state = frontmost app, command, risk reasons)
2. **goal_met** — after a `done "summary"` line, does the action history actually satisfy the goal? (`noul`; if the decider disagrees, the planner gets feedback and keeps working)

## How it works

**Planner.** `deepfall/planner.py` sends the goal, a compact description of the frame (dimensions, frontmost app, accessibility elements with `#N` indices), session history, scratch notes and feedback. The DeepSeek request streams over SSE (`stream_options.include_usage`), and `LineSplitter` parses complete lines as they arrive — each parsed command runs before the next line is generated. Thinking tokens (`reasoning_content`) are counted but not executed. Any OpenAI-compatible endpoint works via `--provider` / `--base-url`.

**Grammar.** `deepfall/grammar.py` is strict: one command per line, coordinates in screenshot pixels (the executor converts to points, Retina-aware). Prose, markdown fences and malformed lines are ignored, never executed. `deepfall commands` prints the full reference, including:

```
move X Y · click X Y [left|right|middle] [x2] · double X Y · drag X1 Y1 X2 Y2
scroll X Y DX DY · type "text" · press cmd+shift+t · hold/release KEY
press #N · focus #N · type #N "text" · point #N "label"
wait MS · open "App or path or URL" · inspect X Y W H
point/circle/arrow/highlight/clear   (ink annotations)
say "..." · note "..." · task add/activate/done · done "summary"
```

**Safety.** `deepfall/safety.py` is a gate every acting command crosses: static rules classify low/medium/high risk from the command plus the frontmost app (typing into Terminal is high risk, destructive verbs are high risk, secure fields and system kill shortcuts are blocked outright and cannot be confirmed). Medium risk asks the decision model, then you (unless `--yes`). The gate never trusts the planner.

**Executor.** `deepfall/executor.py` + `macinput.py` (Quartz `CGEvent`), `ax.py` (Accessibility tree, `#N` refs) and `ink.py` (Pillow annotations rendered onto the frame in guide mode). `dry-run` prints what would happen. `say` can speak with `--speak`.

**Events.** Every session writes a JSONL log to `~/Library/Application Support/Deepfall/sessions/` (override with `DEEPFALL_DATA`), alongside frames, crops and ink renders.

## OpenCode plugin

deepfall plugs into [OpenCode](https://opencode.ai) as a server plugin: a `deepfall` tool for the agent and a `/deepfall` slash command for you, live in every session of OpenCode Desktop and the TUI.

```bash
./opencode-plugin/install.sh              # symlinks the plugin + registers it in ~/.config/opencode/opencode.json
```

Then, right in the chat:

```
/deepfall открой Safari и покажи прогноз погоды в Астане
/deepfall --mode drive --confirm открой Calculator и посчитай 12*8
/deepfall doctor
```

The default mode is `guide` (annotations only, never sends input). After a run the step log is posted into the session and the agent can explain the result. OpenCode reloads the plugin live — no restart. See [`opencode-plugin/README.md`](opencode-plugin/README.md) for flags, options and CLI resolution.

## Project layout

```
deepfall/
  agent.py      capture → plan → gate → decide → execute loop, verification
  planner.py    DeepSeekPlanner (SSE streaming, vision), FakePlanner, LineSplitter
  decider.py    CloudflareDecider (Clef/Jev), LocalDecider, make_decider
  grammar.py    strict per-line command parser
  safety.py     risk classification + gate
  executor.py   runs commands (dry-run aware)
  macinput.py   Quartz pointer/keyboard events
  ax.py         Accessibility tree snapshot + element actions
  frame.py      screenshot capture, blank-frame detection
  screen.py     display geometry, Retina point/pixel conversion
  ink.py        Pillow annotations for guide mode
  prompts.py    system prompt + state rendering
  http.py       JSON / SSE helpers
  events.py     console + JSONL event log
  config.py     provider strings, keys, paths
  cli.py        run | demo | doctor | decide | commands
opencode-plugin/ OpenCode server plugin: deepfall tool + /deepfall command, install.sh, node tests
tests/          37 offline tests (pytest)
```

## Development

```bash
uv sync --extra dev --extra macos
uv run pytest            # offline: no keys, no screen capture needed
uv run deepfall demo
```

## Credits

- Inspired by [Freefall](https://github.com/walidboulanouar/freefall) — same command grammar philosophy and streaming-agent loop, with a different brain.
- Planning: [DeepSeek](https://www.deepseek.com/) API. Decision layer: [Cloudflare Workers AI decision models](https://developers.cloudflare.com/workers-ai/concepts/decision-models/) (Clef) and Jev.

## License

MIT
