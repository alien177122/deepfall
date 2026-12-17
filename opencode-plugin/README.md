# deepfall for OpenCode

OpenCode server plugin: a `deepfall` tool and a `/deepfall` slash command, available in every session of OpenCode Desktop and the TUI.

## Install

```bash
./opencode-plugin/install.sh                # default mode: guide
./opencode-plugin/install.sh --mode drive   # or pick another default
```

The script:

1. symlinks this directory to `~/.config/opencode/plugins/deepfall`;
2. adds `{ "package": ".../plugins/deepfall", "options": { "project": "<repo>", "mode": "guide" } }` to the `plugins` array in `~/.config/opencode/opencode.json` (backup written first).

OpenCode reloads plugins live — `/deepfall` and the `deepfall` tool are available immediately, no restart.

## Use

From the chat composer:

```
/deepfall открой Safari и покажи прогноз погоды в Астане
/deepfall --mode dry-run --steps 4 открой Notes и создай заметку
/deepfall --mode drive --confirm открой Calculator и посчитай 12*8
/deepfall doctor
/deepfall commands
/deepfall stop
/deepfall help
```

Flags: `--mode guide|background|drive|dry-run`, `--decider auto|clef-2|clef|clef-flash|clef-omni|jev|hf|hf:<model>|local|off`, `--provider deepseek:deepseek-flash`, `--steps N`, `--seconds N`, `--thinking off|low|medium|high`, `--confirm` (`--yes`), `--paranoid`, `--speak`, `--verbose`, `--no-ax`, `--no-instant`, `--no-verify`. Shortcuts: `--dry-run`, `--guide`, `--drive`, `--background`.

After a run the step log is posted into the session as a synthetic message (with the goal, mode, exit code, transcript, session log path) and the agent can explain the result.

From the agent, the `deepfall` tool takes the same options as JSON:

```json
{ "goal": "открой Safari и покажи прогноз погоды в Астане", "mode": "guide", "maxSteps": 6 }
```

- `guide` (default) and `dry-run` never send input — annotations only / full simulation.
- `background` and `drive` actually operate the Mac. Risky actions need confirmation; pass `confirm: true` only when the user approved.
- The decision layer (Cloudflare Clef/Jev, Hugging Face via `decider: "hf"` / `"hf:<model>"`, or local rules) checks risky steps and verifies the goal after `done`; pass `verify: false` to skip the goal check.
- Progress lines (`[plan]`, `[run]`, `[skip]`, `[risk]`, `[decide]`, `[say]`, `[done]`, `[error]`) stream into the tool's live status.
- The run is aborted if the model call is cancelled, or with `/deepfall stop`.

## CLI resolution

The plugin starts the deepfall CLI from the repository checkout:

1. `options.command` in `opencode.json` (string or argv array),
2. `$DEEPFALL_BIN`,
3. `<project>/.venv/bin/deepfall`,
4. `uv run --project <project> deepfall`,
5. `deepfall` from `PATH`.

`project` defaults to `$DEEPFALL_HOME`; the installer writes the absolute repo path into `opencode.json`. Keys (`DEEPSEEK_API_KEY`, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`) are read from the OpenCode server's environment, or add them under `options.env`:

```json
{
  "package": "/Users/you/.config/opencode/plugins/deepfall",
  "options": {
    "project": "/Users/you/path/to/deepfall",
    "mode": "guide",
    "decider": "auto",
    "env": { "DEEPSEEK_API_KEY": "sk-...", "HF_TOKEN": "hf_...", "CLOUDFLARE_ACCOUNT_ID": "...", "CLOUDFLARE_API_TOKEN": "..." }
  }
}
```

## Layout

```
opencode-plugin/
  index.ts    Plugin.define({ id: "deepfall" }): tool + command registration
  runner.ts   argv building, launcher resolution, streaming, result formatting
  test/       node --test tests (no OpenCode needed)
  install.sh  symlink + opencode.json registration
```

## Development

```bash
cd opencode-plugin
node --test test/runner.test.ts     # Node 22.6+ (runs TypeScript natively)
```
