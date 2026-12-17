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
