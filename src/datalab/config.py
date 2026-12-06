"""Runtime settings, read from environment variables (optionally via a .env file)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, SecretStr

ROOT = Path(os.environ.get("DATALAB_HOME") or Path(__file__).resolve().parents[2])


class Settings(BaseModel):
    root: Path = ROOT
    workspace_dir: Path = ROOT / "workspace"
    configs_dir: Path = ROOT / "configs"
    llm_mode: Literal["auto", "off"] = "auto"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:8b"
    handoff_delay: float = 0.6  # seconds a handoff stays "active" so it is visible in the UI
    demo_delay: float = 0.5  # seconds per step of the demo workflow (12 agents run in a demo)
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    analytics_dsn: SecretStr | None = None  # runtime role only; admin credentials never reach this process
    commerce_dsn: SecretStr | None = None  # pg_commerce source: commerce analyst role only
    analytics_llm_parser: Literal["off", "auto"] = "off"  # Ollama fallback for unrecognized analytics questions
    analytics_parser_model: str = "qwen3:4b"
    # uc_commerce: the isolated uc-runtime container (ANALYTICS-005). This process holds no UC token and no storage
    # credential; it sends validated intents to the runtime on loopback.
    uc_runtime_url: str | None = None
    uc_runtime_token: SecretStr | None = None  # API -> uc-runtime service token (contract C7); never logged
    # DataLab AI Gateway (ANALYTICS-006 C1): token hashes + expiry (git-ignored) and the versioned policy file
    gateway_state_dir: Path = ROOT / "infra" / "gateway" / ".state"
    gateway_policy: Path = ROOT / "configs" / "gateway" / "policy.yaml"


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def load_settings() -> Settings:
    _load_dotenv(ROOT / ".env")
    env = os.environ.get
    fields: dict[str, object] = {}
    for key, name, cast in [
        ("workspace_dir", "DATALAB_WORKSPACE", Path),
        ("llm_mode", "DATALAB_LLM", str),
        ("ollama_url", "DATALAB_OLLAMA_URL", str),
        ("ollama_model", "DATALAB_OLLAMA_MODEL", str),
        ("handoff_delay", "DATALAB_HANDOFF_DELAY", float),
        ("demo_delay", "DATALAB_DEMO_DELAY", float),
        ("analytics_llm_parser", "DATALAB_ANALYTICS_LLM_PARSER", str),
        ("analytics_parser_model", "DATALAB_ANALYTICS_PARSER_MODEL", str),
        ("uc_runtime_url", "DATALAB_UC_RUNTIME_URL", str),
        ("gateway_state_dir", "DATALAB_GATEWAY_STATE_DIR", Path),
        ("gateway_policy", "DATALAB_GATEWAY_POLICY", Path),
    ]:
        if env(name):
            fields[key] = cast(env(name))
    if env("DATALAB_CORS_ORIGINS"):
        fields["cors_origins"] = [o.strip() for o in env("DATALAB_CORS_ORIGINS", "").split(",") if o.strip()]
    if env("DATALAB_ANALYTICS_DSN"):
        fields["analytics_dsn"] = SecretStr(env("DATALAB_ANALYTICS_DSN", ""))
    if env("DATALAB_COMMERCE_DSN"):
        fields["commerce_dsn"] = SecretStr(env("DATALAB_COMMERCE_DSN", ""))
    if env("DATALAB_UC_RUNTIME_TOKEN"):
        fields["uc_runtime_token"] = SecretStr(env("DATALAB_UC_RUNTIME_TOKEN", ""))
    return Settings(**fields)
