"""Settings: .env + environment + policy file. No hardcoded secrets."""
from __future__ import annotations
import json, os, secrets
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]  # jarvis-desktop/


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_policy() -> dict:
    for name in ("policy.json", "policy.example.json"):
        p = PROJECT_ROOT / "config" / name
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


@dataclass
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    token: str = ""
    provider: str = "auto"          # auto | ollama | openai | router
    ollama_host: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    openai_api_key: str = ""
    max_turns: int = 6
    shell_timeout: int = 30
    project_root: Path = PROJECT_ROOT
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")
    policy: dict = field(default_factory=load_policy)

    @property
    def token_path(self) -> Path:
        return self.data_dir / "token.txt"

    def ensure_token(self) -> str:
        env_tok = os.environ.get("JARVIS_AUTH_TOKEN", "").strip()
        if env_tok:
            self.token = env_tok
            return env_tok
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.token_path.exists():
            self.token = self.token_path.read_text(encoding="utf-8").strip()
        if not self.token:
            self.token = secrets.token_urlsafe(32)
            self.token_path.write_text(self.token, encoding="utf-8")
        return self.token


def load_settings() -> Settings:
    _load_dotenv(PROJECT_ROOT / ".env")
    pol = load_policy()
    s = Settings(
        host=os.environ.get("JARVIS_HOST", "127.0.0.1"),
        port=int(os.environ.get("JARVIS_PORT", "8765") or 8765),
        provider=os.environ.get("JARVIS_PROVIDER", "auto").lower(),
        ollama_host=os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/"),
        ollama_model=os.environ.get("OLLAMA_MODEL", "qwen2.5:3b"),
        openai_base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
        openai_model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
        openai_api_key=os.environ.get("OPENAI_API_KEY", ""),
        max_turns=int(os.environ.get("JARVIS_MAX_TURNS", str(pol.get("max_turns", 6)))),
        shell_timeout=int(pol.get("shell_timeout_seconds", 30)),
        policy=pol,
    )
    s.ensure_token()
    return s
