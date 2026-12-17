# deepfall

**Voice and screen agent for macOS. DeepSeek plans, Cloudflare Clef or Hugging Face decides.**

`deepfall` is an independent, prompt-first rework of the [Freefall](https://github.com/walidboulanouar/freefall) idea by [Boulanouar Walid](https://github.com/walidboulanouar), built around two other models:

- **Planner — DeepSeek** (`deepseek-flash`, vision-capable, streaming). Sees the screenshot + accessibility tree, writes one command per line, and acts line by line while it is still streaming.
- **Decider — Cloudflare decision models** (`clef-2` by default), **Hugging Face** (`hf`, `hf:<model>` via the Inference Providers router) or local rules. Answers small typed questions ("may I press this?", "is the goal met?") with probabilities instead of prose, so the big model only plans.
- **Verification** — when the planner says `done`, the decider checks whether the goal is really met. If it disagrees, the planner gets feedback and keeps working instead of stopping. `--no-verify` turns this off.
- **Safety corpus** — the latest AI-agent security incident dump from Hugging Face is the offline test corpus for the safety gate: `deepfall corpus --refresh` downloads it, `deepfall doctor` and `deepfall corpus --check` run the probes.

Everything runs locally on your Mac. No keys are written to disk; they are read from the environment.

```
   screen ──▶ frame ──▶ DeepSeek (planner, streaming)
                          │
                          ▼  one command per line
                        grammar (strict, prose is skipped)
                          │
                          ▼
                        safety gate (rules ─▶ Clef / Jev / HF ─▶ you)
                          │
                          ▼
                        executor ──▶ macOS (Quartz / CGEvent / Accessibility)
                          │
                          ▼
                        done ──▶ decider verifies goal_met ──▶ feedback loop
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
| `HF_TOKEN` | Hugging Face decider (`hf`, `hf:<model>`) — also accepts `HUGGINGFACE_HUB_TOKEN` / `HUGGINGFACE_API_KEY` | <https://huggingface.co/settings/tokens> |
| `DEEPFALL_HF_MODEL` | optional HF model override (default `Qwen/Qwen3-8B`; `provider` suffix like `:fastest` works) | — |
| `DEEPFALL_DECIDER` | override what `auto` picks (`clef-2`, `hf`, `hf:<model>`, `local`, …) | — |

`--decider auto` picks `clef-2` when Cloudflare credentials exist, then `hf` when an HF token exists, then `local` rules. No keys at all? The static safety gate and deterministic keyword rules still work. No DeepSeek key? `deepfall demo` uses a scripted planner.

## CLI

```
deepfall run GOAL...        run a goal
deepfall demo               offline demo: scripted planner, local decider, synthetic screen
deepfall doctor [--live]    permissions, dependencies, API keys (DeepSeek, Cloudflare, Hugging Face) and the safety corpus
deepfall corpus [--refresh] [--check] [--json]   cyber-safety corpus from Hugging Face + safety gate probes
deepfall decide ...         ask the decision model one typed question
deepfall commands           print the command grammar the planner sees
```

Useful `run` flags:

| Flag | Default | Meaning |
| --- | --- | --- |
| `--mode dry-run\|background\|drive\|guide` | `dry-run` | `dry-run`: simulate everything; `guide`: annotate the screen with ink only; `background`: act without moving your cursor visibly where possible; `drive`: full pointer + keyboard control |
| `--provider deepseek:deepseek-flash` | `deepseek:deepseek-flash` | planner; also `openai:*`, `openrouter:*`, or `ollama:model` for a local OpenAI-compatible server |
| `--decider auto\|clef-2\|clef\|clef-flash\|clef-omni\|jev\|jev-1.14\|hf\|hf:<model>\|local\|off` | `auto` | decision model; `auto` picks `clef-2` with Cloudflare credentials, else `hf` with an HF token, else `local` |
| `--no-verify` | off | skip the decider `goal_met` check after `done` |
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

**Hugging Face** (`--decider hf`, `hf:<model>`, or `auto` with `HF_TOKEN`) asks any chat model on the [Inference Providers router](https://router.huggingface.co/v1) for the same typed answers as strict JSON:

```bash
export HF_TOKEN=hf_...
deepfall decide --decider hf --type noul \
  --instructions "Is this support request urgent?" \
  --state "Checkout has been failing for every customer for the last hour."
deepfall decide --decider hf:Qwen/Qwen3-8B:fastest --type choice --name team \
  --instructions "Which team should handle this invoice?" \
  --criteria billing="Invoices and payments" support="Customer questions" \
  --state "Invoice #1042 is overdue"
```

The model gets the state, the questions and a strict output contract (`{"p": 0.0-1.0}` for `noul`, `{"choice": "<key>", "p": ...}` for `choice`, `{"score": <index>}` for `score`). `DEEPFALL_HF_MODEL` changes the default model (`Qwen/Qwen3-8B`).

Inside the agent loop the decider is asked two things:

1. **confirm** — should this medium/high-risk action be allowed? (`noul`, state = frontmost app, command, risk reasons)
2. **goal_met** — after a `done "summary"` line, does the action history actually satisfy the goal? (`noul`)

### Verification

When the planner emits `done`, `Agent._verify` asks the decider `goal_met` with the goal and the recent action history:

- **met** → the run finishes with `Result.verified = True`;
- **not met** → the log shows `[decide] <decider>: goal may not be met (N%)`, the planner receives feedback ("verification says the goal is not met yet…") and a `VERIFY … continue` history line, and the loop keeps going until the step budget runs out (`Result.verified = False`, exit code 1);
- decider off, `--no-verify`, or an API error → the planner's `done` stands (`verified = None`).

The goal check costs one extra decider call per `done`; cheap decision models (Clef, a small HF model) keep the loop fast.

### Safety corpus

`deepfall corpus --refresh` downloads the latest public AI-agent security incident database from Hugging Face into the app data directory (`~/Library/Application Support/Deepfall/corpus`, never the repo) and `deepfall corpus --check` runs the static safety gate against 15 probe commands derived from real incidents (terminal exfiltration, `sudo rm -rf`, privileged containers, approval-bypass flags, secure fields, destructive clicks, system kill…). Each probe records how many incidents justify it, so a gap in `deepfall/safety.py` shows up as a concrete failing probe with example incident ids.

The default source is [`doletskyisergey/autonomous-ai-agent-security-incidents-2026`](https://huggingface.co/datasets/doletskyisergey/autonomous-ai-agent-security-incidents-2026) (CC-BY-4.0, 110 incidents). Datasets whose README marks its values as a monitored canary trap are skipped and their payload is never downloaded. `deepfall doctor` shows the corpus status and probe results.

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

The OpenCode bridge lives in its own repository: **[opencode-deepfall](https://github.com/alien177122/opencode-deepfall)** — instant macOS control for any model in OpenCode (Desktop and TUI).

```bash
git clone https://github.com/alien177122/opencode-deepfall.git
cd opencode-deepfall && ./install.sh --project /path/to/deepfall
```

It registers the `deepfall` tool (tool calling and Code Mode), the `/deepfall` and `/mac` slash commands (they run without a model turn) and a context hint injected into every request. OpenCode reloads the plugin live — no restart. See the [opencode-deepfall README](https://github.com/alien177122/opencode-deepfall#readme) for flags, options and engine resolution.

## Project layout

```
deepfall/
  agent.py      capture → plan → gate → decide → execute loop, verification
  planner.py    DeepSeekPlanner (SSE streaming, vision), FakePlanner, LineSplitter
  decider.py    CloudflareDecider (Clef/Jev), HuggingFaceDecider (router), LocalDecider, make_decider
  corpus.py     Hugging Face cyber-incident corpus, safety gate probes, canary guard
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
  cli.py        run | demo | doctor | decide | corpus | commands
tests/          52 offline tests (pytest)
```

## Development

```bash
uv sync --extra dev --extra macos
uv run pytest            # offline: no keys, no screen capture needed
uv run deepfall demo
```

## Credits

- Inspired by [Freefall](https://github.com/walidboulanouar/freefall) by [Boulanouar Walid (@walidboulanouar)](https://github.com/walidboulanouar) — the original macOS voice + screen agent; same one-line command grammar philosophy and streaming-agent loop, with a different brain. Freefall is MIT-licensed; this project is independent and not affiliated with it.
- Planning: [DeepSeek](https://www.deepseek.com/) API. Decision layer: [Cloudflare Workers AI decision models](https://developers.cloudflare.com/workers-ai/concepts/decision-models/) (Clef) and Jev, plus [Hugging Face Inference Providers](https://huggingface.co/docs/inference-providers) for chat-model judges.
- Safety corpus: [Autonomous AI Agent Security Incidents of 2026](https://huggingface.co/datasets/doletskyisergey/autonomous-ai-agent-security-incidents-2026) by S. Doletskyi (CC-BY-4.0).

## License

MIT
