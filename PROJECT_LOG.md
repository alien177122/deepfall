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

### Проверки v2: Hugging Face, цикл верификации, кибербез-корпус (2026-12-17)
- `decider.py`: добавлен `HuggingFaceDecider` (Inference Providers router `https://router.huggingface.co/v1/chat/completions`, токен `HF_TOKEN` / `HUGGINGFACE_HUB_TOKEN` / `HUGGINGFACE_API_KEY`, модель по умолчанию `Qwen/Qwen3-8B`, override `DEEPFALL_HF_MODEL`, спецификация `hf:<model>`), строгий JSON-контракт для `noul`/`choice`/`score`, `parse_hf_answers`, `_extract_json_object`. `auto`: Cloudflare → Hugging Face → local; `DEEPFALL_DECIDER` переопределяет `auto`, явный флаг имеет приоритет.
- `agent.py`: верификация после `done` стала гейтом: `_verify` возвращает `bool | None`; при отказе decider'а — запись `VERIFY … continue` в history, feedback планировщику, цикл продолжается; `Result.verified`; `Config.verify` + флаг `--no-verify`; ошибка decider'а трактуется как «нет мнения».
- `safety.py`: расширен `SHELLISH` (pipe в `sh`/`wget`, `kill -9`, `docker run --privileged`, `kubectl exec/delete`, `ssh`/`scp`/`nc`, `printenv`, `env |`, `.ssh/`, `id_rsa`, `.env`, `.aws/`, `security find-*-password`, `--yolo` и др.).
- `corpus.py` + CLI `deepfall corpus [--refresh] [--force] [--check] [--json]`: загружен датасет `doletskyisergey/autonomous-ai-agent-security-incidents-2026` (CC-BY-4.0, 110 инцидентов, revision `f9762071`) в `~/Library/Application Support/Deepfall/corpus` (вне репозитория); canary-guard пропускает датасеты с «research canary / monitored canary token» (например `evalbench-archive/exploitgym-2026-07`) и не скачивает их payload; 15 probe-команд для safety gate, маппинг на реальные инциденты (78/110), отчёт в `doctor`.
- `doctor`: секции «Decider (Hugging Face)» (+ `--live` вопрос через HF) и «Safety corpus (Hugging Face)».
- Тесты: 52 pytest (HF decider request/parse/errors, make_decider/auto, shellish, verify-цикл, corpus fetch/cache/canary/check/CLI/doctor) + 17 node — все зелёные.
- OpenCode-плагин: tool schema + `verify: false`, флаг `--no-verify`; проверено live в OpenCode (tool с `verify: false`, `provider: fake:demo`).
- Офлайн-проверка: `deepfall corpus --refresh` (110 инцидентов, 15/15 probes, 78/110 mapped; повторный запуск — cached), `deepfall doctor` ✓, `deepfall demo` ✓. Ключи DeepSeek/Cloudflare/HF не заданы — live-проверки ждут ключей.

### Вынос OpenCode-плагина в отдельный репозиторий (2026-12-17)
- OpenCode-плагин вынесен из `deepfall/opencode-plugin/` в самостоятельный репозиторий **opencode-deepfall**: https://github.com/alien177122/opencode-deepfall (локально: `/Users/stevengord/Documents/Проект по умолчанию/opencode-deepfall`).
- В новом репо добавлены: context-hook с подсказкой для каждой модели (`CONTEXT_HINT`), алиас-команда `/mac` (общий executor с `/deepfall`), self-contained `install.sh` (ищет/клонирует движок deepfall, ставит runtime, symlink, plugins + permissions allow в `opencode.json`), 18 node-тестов, README, PROJECT_LOG, MIT LICENSE.
- Установка обновлена: `~/.config/opencode/plugins/deepfall` → новый репо; в `opencode.json` добавлен `permissions: [{"action":"deepfall","resource":"*","effect":"allow"}]`; OpenCode подхватил плагин без перезапуска (в `/api/command` появились `deepfall` и `mac`); live-проверка: `/mac doctor` на временной сессии и tool `deepfall` (fake:demo, verify:false) работают.
- В deepfall README — ссылка на новый репо; папка `opencode-plugin/` из этого репо удалена (канонический источник — opencode-deepfall).

### Кредит автору Freefall (2026-12-17)
- В README, раздел Credits, явно указан автор исходной идеи: **Freefall — Boulanouar Walid ([@walidboulanouar](https://github.com/walidboulanouar))** со ссылкой на репозиторий; отмечено, что deepfall — независимая переработка под DeepSeek + Cloudflare/Hugging Face, не аффилированная с Freefall (MIT).
