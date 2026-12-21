import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = "alarm-review-demo/0.1"
FINGERPRINT_SECRET = "7E#2p9!kLmNqR$sT&vWxYz@2024"
DEFAULT_ENDPOINTS = {
    "typesafe": "https://api.apikey.fan/v1/systemone",
    "alibaba": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
}
DEFAULT_MODELS = {"typesafe": "jev-latest", "alibaba": "qwen-vl-max"}
ALLOWED_MODELS = {
    "typesafe": ("jev-latest", "jev-1.14.0", "jev-1.13.0"),
    "alibaba": ("qwen-vl-max", "qwen-vl-plus"),
}


@dataclass(frozen=True)
class ProviderSettings:
    api_key: str = field(default="", repr=False)
    model: str = ""
    endpoint: str = ""

    @property
    def configured(self):
        return bool(self.api_key and self.model and self.endpoint)


@dataclass(frozen=True)
class Config:
    base: str = "http://172.19.11.152:8081"
    username: str = field(default_factory=lambda: os.getenv("CRIP_USERNAME", "admin"), repr=False)
    password: str = field(default_factory=lambda: os.getenv("CRIP_PASSWORD", ""), repr=False)
    fingerprint_key: str = field(default=FINGERPRINT_SECRET, repr=False)
    providers: dict[str, ProviderSettings] = field(default_factory=dict, repr=False)
    positive: float = field(
        default_factory=lambda: float(os.getenv("TYPESAFE_POSITIVE_THRESHOLD", "0.7"))
    )
    negative: float = field(
        default_factory=lambda: float(os.getenv("TYPESAFE_NEGATIVE_THRESHOLD", "0.3"))
    )
    database: Path = ROOT / ".data" / "reviews.sqlite3"
    config_path: Path = field(
        default_factory=lambda: Path(
            os.getenv("AI_CONFIG_FILE", str(ROOT / ".data" / "ai-config.json"))
        ),
        repr=False,
    )
    selected_provider: str = "typesafe"

    def __post_init__(self):
        if not 0 <= self.negative < self.positive <= 1:
            raise ValueError("Invalid TypeSafe thresholds")
        object.__setattr__(self, "providers", dict(self.providers))

    @classmethod
    def from_environment(cls):
        path = Path(os.getenv("AI_CONFIG_FILE", str(ROOT / ".data" / "ai-config.json")))
        if not path.is_file():
            return cls(config_path=path)
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls(config_path=path)
        return cls.from_document(document, config_path=path)

    @classmethod
    def from_document(cls, document, **kwargs):
        ai = document.get("ai", {}) if isinstance(document, dict) else {}
        raw_providers = ai.get("providers", {}) if isinstance(ai, dict) else {}
        providers = {}
        if isinstance(raw_providers, dict):
            for name in DEFAULT_ENDPOINTS:
                if name not in raw_providers:
                    continue
                raw = raw_providers.get(name, {})
                if isinstance(raw, dict):
                    providers[name] = ProviderSettings(
                        api_key=str(raw.get("api_key") or ""),
                        model=str(raw.get("model") or DEFAULT_MODELS[name]),
                        endpoint=str(raw.get("endpoint") or DEFAULT_ENDPOINTS[name]),
                    )
        selected = ai.get("provider", "typesafe") if isinstance(ai, dict) else "typesafe"
        return cls(
            providers=providers,
            selected_provider=selected if selected in DEFAULT_ENDPOINTS else "typesafe",
            **kwargs,
        )

    def provider_settings(self, name=None):
        return self.providers.get(name or self.selected_provider)

    def save_providers(self, selected, providers):
        document = {
            "ai": {
                "provider": selected,
                "providers": {
                    name: {
                        "api_key": settings.api_key,
                        "model": settings.model,
                        "endpoint": settings.endpoint,
                    }
                    for name, settings in providers.items()
                },
            }
        }
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.config_path.with_suffix(self.config_path.suffix + ".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.config_path)

    @property
    def crip_configured(self):
        return bool(self.username and self.password and self.fingerprint_key)
