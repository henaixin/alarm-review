import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
UA = "alarm-review-demo/0.1"
MODEL = "jev-1.14.0"
# App constant, kept in sync with coglink crip_call.py (not a credential).
FINGERPRINT_SECRET = "7E#2p9!kLmNqR$sT&vWxYz@2024"


def _yaml_settings():
    """Read the small, documented configuration subset without adding a dependency."""
    path = Path(os.getenv("ALARM_REVIEW_CONFIG", ROOT / "config.yaml"))
    if not path.is_file():
        return {}
    values = {}
    section = ""
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip() or ":" not in line:
            continue
        indent = len(line) - len(line.lstrip())
        key, value = (part.strip() for part in line.split(":", 1))
        if not value:
            section = key if not indent else section
            continue
        value = value.strip().strip("\"'")
        values[f"{section}.{key}" if section and indent else key] = value
    return values


def _setting(name, default, *yaml_names):
    environment = os.getenv(name)
    if environment is not None:
        return environment
    values = _yaml_settings()
    for yaml_name in yaml_names:
        if yaml_name in values:
            return values[yaml_name]
    return default


@dataclass(frozen=True)
class Config:
    base: str = "http://172.19.11.152:8081"
    username: str = field(default_factory=lambda: os.getenv("CRIP_USERNAME", "admin"), repr=False)
    password: str = field(default_factory=lambda: os.getenv("CRIP_PASSWORD", ""), repr=False)
    fingerprint_key: str = field(default=FINGERPRINT_SECRET, repr=False)
    typesafe_key: str = field(
        default_factory=lambda: _setting("TYPESAFE_API_KEY", "", "typesafe_key", "typesafe.key"),
        repr=False,
    )
    provider: str = field(
        default_factory=lambda: _setting("REVIEW_PROVIDER", "typesafe", "provider")
    )
    alibaba_key: str = field(
        default_factory=lambda: _setting("ALIBABA_API_KEY", "", "alibaba.key"), repr=False
    )
    alibaba_endpoint: str = field(
        default_factory=lambda: _setting(
            "ALIBABA_ENDPOINT", "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
            "alibaba.endpoint",
        )
    )
    alibaba_model: str = field(
        default_factory=lambda: _setting("ALIBABA_MODEL", "qwen-vl-max", "alibaba.model")
    )
    positive: float = field(
        default_factory=lambda: float(os.getenv("TYPESAFE_POSITIVE_THRESHOLD", "0.7"))
    )
    negative: float = field(
        default_factory=lambda: float(os.getenv("TYPESAFE_NEGATIVE_THRESHOLD", "0.3"))
    )
    database: Path = ROOT / ".data" / "reviews.sqlite3"

    def __post_init__(self):
        if not 0 <= self.negative < self.positive <= 1:
            raise ValueError("Invalid TypeSafe thresholds")
        if self.provider not in {"typesafe", "alibaba"}:
            raise ValueError("Invalid review provider. Expected 'typesafe' or 'alibaba'")
        if self.provider == "alibaba":
            if any(
                character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F
                for character in self.alibaba_endpoint
            ):
                raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL")
            try:
                parsed = urlparse(self.alibaba_endpoint)
                port = parsed.port
            except ValueError:
                raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL") from None
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL")
            if port is not None and not 1 <= port <= 65535:
                raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL")
            if not self.alibaba_model.strip():
                raise ValueError("Invalid Alibaba model. It must not be empty")

    @property
    def crip_configured(self):
        return bool(self.username and self.password and self.fingerprint_key)
