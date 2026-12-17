# PROJECT_LOG — deepfall

## 2026-12-17
- Инициализирован проект **deepfall** (изначально `freefall-ds`, переименован): голосовой + экранный агент для macOS в духе Freefall, но на DeepSeek (планировщик) и Cloudflare Clef/Jev (решающий слой).
- Реализованы модули: `config.py`, `events.py`, `screen.py`, `frame.py`, `macinput.py`, `ax.py`, `grammar.py`, `safety.py`, `http.py`, `prompts.py`, `planner.py`, `decider.py`, `ink.py`, `executor.py`, `agent.py`, `cli.py`.
- Провайдер по умолчанию: `deepseek:deepseek-flash` (vision, SSE-стриминг, thinking off/low/medium/high).
- Decider: `clef-2` (Workers AI напрямую) по умолчанию при наличии `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`; также `clef`, `clef-flash`, `clef-omni`, `jev`, `jev-1.14` (AI Gateway, `CLOUDFLARE_GATEWAY_ID`), `local`, `off`, `auto`.
- CLI: `deepfall run | demo | doctor | decide | commands`; режимы `dry-run | background | drive | guide`.
- Тесты (pytest, офлайн, 37 шт.): `tests/test_grammar.py`, `tests/test_safety_and_decider.py`, `tests/test_planner.py`, `tests/test_agent.py` — все проходят.
- `uv sync --extra dev --extra macos` прошёл; `deepfall doctor` — все проверки окружения ✓ (pyobjc Quartz + Accessibility trusted, screencapture работает).
- `deepfall demo --delay 0` — офлайн-демо работает без ключей.
- Написан `README.md`, `.env.example`, `.gitignore`.
- Опубликовано на GitHub: https://github.com/alien177122/deepfall

### OpenCode-плагин (вечер 2026-12-17)
- Добавлен пакет `opencode-plugin/` — серверный плагин OpenCode V2 (`Plugin.define({ id: "deepfall" })`):
  - tool `deepfall` (goal, mode, confirm, decider, provider, maxSteps, maxSeconds, thinking, paranoid, speak, verbose) — запускает `deepfall run`, стримит прогресс в `context.progress`, поддерживает отмену через `context.signal`;
  - команда `/deepfall <goal> [flags] | doctor | commands | stop | help` — результат постится в сессию как synthetic-сообщение (агент может объяснить итог);
  - `runner.ts` — чистая логика: разбор аргументов, сборка argv, выбор лаунчера (options.command → DEEPFALL_BIN → `.venv/bin/deepfall` → `uv run --project` → PATH), стриминг stdout+stderr, watchdog, abort, форматирование результата;
  - `install.sh` — symlink в `~/.config/opencode/plugins/deepfall` + регистрация в `~/.config/opencode/opencode.json` (с бэкапом);
  - `test/runner.test.ts` — 17 тестов (node --test), все проходят.
- Плагин установлен в живой OpenCode Desktop (`mode: guide`, `project: <repo>`): OpenCode подхватил его без перезапуска; в этой же сессии появился tool `deepfall` (проверен офлайн-запуск `provider: fake:demo`, `dry-run`), команда `/deepfall` видна в `/api/command`.
- Проверено live через OpenCode API на временной сессии (удалена): `/deepfall doctor` и `/deepfall --mode dry-run --provider fake:demo --decider local ...` постят лог в сессию, конкурентный запуск отклоняется, `/deepfall stop` завершает процесс.
- Обновлены `README.md` (секция OpenCode) и `opencode-plugin/README.md`.
- Тесты: 37 pytest + 17 node — все зелёные. Коммит и push в origin/main.
