"""Configuration: provider strings, keys and session settings.

Nothing is written to disk: keys are read from the environment at call time,
the same rule Freefall follows.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MODEL = "deepseek-flash"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"

PROVIDER_KEYS = {
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openai-compatible": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "ollama": "OLLAMA_API_KEY",
    "lmstudio": "LMSTUDIO_API_KEY",
    "vllm": "VLLM_API_KEY",
}

MODES = ("dry-run", "background", "drive", "guide")


def app_dir() -> Path:
    """Data directory for frames, ink renders and session logs."""
    raw = os.environ.get("DEEPFALL_DATA")
    base = Path(raw).expanduser() if raw else Path.home() / "Library" / "Application Support" / "Deepfall"
    base.mkdir(parents=True, exist_ok=True)
    return base


def split_provider(spec: str) -> tuple[str, str]:
    """``deepseek:deepseek-flash`` -> ``("deepseek", "deepseek-flash")``."""
    spec = (spec or "").strip()
    if ":" in spec:
        vendor, model = spec.split(":", 1)
        return vendor.strip().lower(), model.strip() or DEFAULT_MODEL
    return "deepseek", spec or DEFAULT_MODEL


@dataclass
class Config:
    provider: str = f"deepseek:{DEFAULT_MODEL}"
    decider: str = "auto"
    mode: str = "dry-run"
    max_steps: int = 8
    max_seconds: float = 180.0
    max_width: int = 1280
    settle_ms: int = 350
    timeout: float = 90.0
    base_url: str | None = None
    key_env: dict[str, str] = field(default_factory=dict)
    yes: bool = False
    paranoid: bool = False
    speak: bool = False
    private_app: str | None = None
    exclude_app: str | None = None
    thinking: str | None = None
    verbose: bool = False
    no_ax: bool = False
    no_instant: bool = False
    verify: bool = True

    @property
    def vendor(self) -> str:
        return split_provider(self.provider)[0]

    @property
    def model(self) -> str:
        return split_provider(self.provider)[1]

    def key_for(self, vendor: str | None = None) -> str | None:
        """Read a key from the environment, honouring ``--key-env vendor=VAR``."""
        vendor = vendor or self.vendor
        env_name = self.key_env.get(vendor) or PROVIDER_KEYS.get(vendor)
        if env_name:
            value = os.environ.get(env_name)
            if value:
                return value
        return None

    def endpoint(self) -> str:
        """Chat-completions endpoint for the planner."""
        base = self.base_url or os.environ.get("DEEPFALL_BASE_URL")
        if not base:
            base = DEEPSEEK_BASE_URL if self.vendor == "deepseek" else "https://api.openai.com/v1"
        base = base.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"
