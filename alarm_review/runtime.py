"""Runtime assembly and the single supported AI provider configuration model."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

import httpx
import yaml

from .alibaba import ALIBABA_MODELS, AlibabaAdapter
from .crip import CripAdapter, CripError
from .review import ReviewService
from .status import StatusService
from .storage import LocalStore
from .typesafe import (
    DEFAULT_NEGATIVE_THRESHOLD,
    DEFAULT_POSITIVE_THRESHOLD,
    ENDPOINT as TYPESAFE_ENDPOINT,
    MODELS as TYPESAFE_MODELS,
    TypeSafeAdapter,
    validate_thresholds,
)


def _default_alibaba_endpoint() -> str:
    return "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"


@dataclass(frozen=True)
class ProviderConfig:
    api_key: str = ""
    model: str = ""
    endpoint: str = ""


@dataclass(frozen=True)
class Runtime:
    crip: CripAdapter
    review: ReviewService
    client: httpx.AsyncClient


@dataclass(frozen=True)
class RuntimeConfig:
    base: str
    username: str
    password: str
    fingerprint_key: str
    # These aliases keep old Python callers constructible. Configuration files use providers only.
    typesafe_key: str = ""
    provider: str = "typesafe"
    alibaba_key: str = ""
    alibaba_endpoint: str = ""
    alibaba_model: str = ""
    positive: float = DEFAULT_POSITIVE_THRESHOLD
    negative: float = DEFAULT_NEGATIVE_THRESHOLD
    database: Path = Path(".data/reviews.sqlite3")
    providers: Mapping[str, ProviderConfig] = field(default_factory=dict)

    def __post_init__(self):
        if self.provider not in {"typesafe", "alibaba"}:
            raise ValueError("Invalid review provider. Expected 'typesafe' or 'alibaba'")
        providers = dict(self.providers)
        if not providers and self.provider == "alibaba" and (self.alibaba_key or self.alibaba_endpoint or self.alibaba_model):
            _validate_provider(
                "alibaba",
                ProviderConfig(
                    self.alibaba_key, self.alibaba_model or "qwen-vl-max", self.alibaba_endpoint
                ),
            )
        if not providers and (self.typesafe_key or self.alibaba_key):
            providers = {
                "typesafe": ProviderConfig(self.typesafe_key, "jev-latest", TYPESAFE_ENDPOINT),
                "alibaba": ProviderConfig(
                    self.alibaba_key, self.alibaba_model or "qwen-vl-max",
                    self.alibaba_endpoint or _default_alibaba_endpoint(),
                ),
            }
        object.__setattr__(self, "providers", providers)
        for name, config in providers.items():
            if name not in {"typesafe", "alibaba"}:
                raise ValueError(f"Invalid review provider: {name}")
            _validate_provider(name, config)
        positive, negative = validate_thresholds(self.positive, self.negative)
        object.__setattr__(self, "positive", positive)
        object.__setattr__(self, "negative", negative)

    def provider_config(self, name: str | None = None) -> ProviderConfig:
        return self.providers.get(name or self.provider, ProviderConfig())

    def with_overrides(self, **_unused):
        raise ValueError("Provider overrides are disabled. Save provider configuration first")

    @classmethod
    def from_file(cls, path: str | Path) -> "RuntimeConfig":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        platform = raw.get("platform") or {}
        ai = raw.get("ai") or {}
        storage = raw.get("storage") or {}
        provider_values = ai.get("providers")
        providers: dict[str, ProviderConfig] = {}
        if isinstance(provider_values, dict):
            for name in ("typesafe", "alibaba"):
                value = provider_values.get(name)
                if isinstance(value, dict):
                    providers[name] = ProviderConfig(
                        _secret(value, "api_key", "api_key_env"),
                        str(value.get("model") or _default_model(name)),
                        str(value.get("endpoint") or _default_endpoint(name)),
                    )
        selected = os.getenv("REVIEW_PROVIDER") or str(ai.get("provider") or "typesafe")
        database = storage.get("database")
        if database:
            database_path = Path(os.path.expandvars(str(database)))
        else:
            directory = storage.get("directory") or os.getenv("LOCALAPPDATA")
            database_path = (Path(os.path.expandvars(str(directory))) / "reviews.sqlite3"
                             if directory else Path(".data/reviews.sqlite3"))
        typesafe = providers.get("typesafe", ProviderConfig())
        alibaba = providers.get("alibaba", ProviderConfig())
        return cls(
            str(platform.get("base_url") or ""), str(platform.get("username") or "admin"),
            _secret(platform, "password", "password_env"),
            str(platform.get("fingerprint") or os.getenv("CRIP_FINGERPRINT", "7E#2p9!kLmNqR$sT&vWxYz@2024")),
            typesafe.api_key, selected, alibaba.api_key, alibaba.endpoint, alibaba.model,
            float(ai.get("positive_threshold", DEFAULT_POSITIVE_THRESHOLD)),
            float(ai.get("negative_threshold", DEFAULT_NEGATIVE_THRESHOLD)),
            database_path, providers,
        )

    @classmethod
    def from_env(cls) -> "RuntimeConfig":
        providers = {
            "typesafe": ProviderConfig(
                os.getenv("TYPESAFE_API_KEY", ""), os.getenv("TYPESAFE_MODEL", "jev-latest"),
                os.getenv("TYPESAFE_ENDPOINT", TYPESAFE_ENDPOINT),
            ),
            "alibaba": ProviderConfig(
                os.getenv("ALIBABA_API_KEY", ""), os.getenv("ALIBABA_MODEL", "qwen-vl-max"),
                os.getenv("ALIBABA_ENDPOINT", _default_alibaba_endpoint()),
            ),
        }
        selected = os.getenv("REVIEW_PROVIDER", "typesafe")
        active = providers.get(selected, ProviderConfig())
        return cls(
            os.getenv("CRIP_URL", os.getenv("CRIP_BASE_URL", "")),
            os.getenv("CRIP_USER", os.getenv("CRIP_USERNAME", "admin")),
            os.getenv("CRIP_PASSWD", os.getenv("CRIP_PASSWORD", "")),
            os.getenv("CRIP_FINGERPRINT", "7E#2p9!kLmNqR$sT&vWxYz@2024"),
            active.api_key, selected, providers["alibaba"].api_key,
            providers["alibaba"].endpoint, providers["alibaba"].model,
            float(os.getenv(
                "ALARM_REVIEW_POSITIVE_THRESHOLD",
                os.getenv("TYPESAFE_POSITIVE_THRESHOLD", str(DEFAULT_POSITIVE_THRESHOLD)),
            )),
            float(os.getenv(
                "ALARM_REVIEW_NEGATIVE_THRESHOLD",
                os.getenv("TYPESAFE_NEGATIVE_THRESHOLD", str(DEFAULT_NEGATIVE_THRESHOLD)),
            )),
            Path(os.getenv("ALARM_REVIEW_DATABASE", str(Path(os.getenv("LOCALAPPDATA", ".data")) / "AlarmReview" / "reviews.sqlite3"))),
            providers,
        )


def from_environment(store: LocalStore) -> Runtime | None:
    settings = RuntimeConfig.from_env()
    active = settings.provider_config()
    if not all((settings.base, settings.username, settings.password, active.api_key)):
        return None
    client = httpx.AsyncClient(timeout=30, trust_env=False)
    platform = type("PlatformConfig", (), {})()
    platform.base, platform.username = settings.base, settings.username
    platform.password, platform.fingerprint_key = settings.password, settings.fingerprint_key
    crip = CripAdapter(platform, client)
    photo_provider = _photo_provider(crip)

    def analyzer_factory(positive: float, negative: float):
        return _build_analyzer(
            settings, client, photo_provider, positive=positive, negative=negative
        )

    return Runtime(
        crip,
        ReviewService(
            store,
            analyzer_factory(settings.positive, settings.negative),
            analyzer_factory,
            StatusService(crip, store),
        ),
        client,
    )


def create_runtime(config: RuntimeConfig | None = None, *, client=None, analyzer=None) -> Runtime:
    settings = config or RuntimeConfig.from_env()
    client = client or httpx.AsyncClient(timeout=30, trust_env=False)
    platform = type("PlatformConfig", (), {})()
    platform.base, platform.username = settings.base, settings.username
    platform.password, platform.fingerprint_key = settings.password, settings.fingerprint_key
    crip = CripAdapter(platform, client)
    store = LocalStore(settings.database)
    photo_provider = _photo_provider(crip)

    def analyzer_factory(positive: float, negative: float):
        return _build_analyzer(
            settings, client, photo_provider, positive=positive, negative=negative
        )

    if analyzer is None:
        analyzer = analyzer_factory(settings.positive, settings.negative)
    else:
        analyzer_factory = None
    return Runtime(
        crip,
        ReviewService(store, analyzer, analyzer_factory, StatusService(crip, store)),
        client,
    )


def _default_model(name: str) -> str:
    return "jev-latest" if name == "typesafe" else "qwen-vl-max"


def _default_endpoint(name: str) -> str:
    return TYPESAFE_ENDPOINT if name == "typesafe" else _default_alibaba_endpoint()


def _secret(mapping: Mapping[str, object], key: str, env_key: str) -> str:
    configured = mapping.get(key)
    if configured not in (None, ""):
        return str(configured)
    env_name = mapping.get(env_key)
    return os.getenv(str(env_name), "") if env_name else ""


def _validate_provider(name: str, config: ProviderConfig) -> None:
    if not config.endpoint or any(character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in config.endpoint):
        raise ValueError(f"Invalid {name.title()} endpoint. Expected an http(s) URL")
    try:
        parsed = urlparse(config.endpoint)
        port = parsed.port
    except ValueError:
        raise ValueError(f"Invalid {name.title()} endpoint. Expected an http(s) URL") from None
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError(f"Invalid {name.title()} endpoint. Expected an http(s) URL")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError(f"Invalid {name.title()} endpoint. Expected an http(s) URL")
    if name == "alibaba" and config.model not in ALIBABA_MODELS:
        raise ValueError("Invalid Alibaba model")
    if name == "typesafe" and config.model not in TYPESAFE_MODELS:
        raise ValueError("Invalid TypeSafe model")


def _photo_provider(crip: CripAdapter):
    async def fetch(alarm) -> bytes:
        if not alarm.image_url:
            raise CripError("CRIP_IMAGE_URL_INVALID")
        return await crip.image(alarm.image_url)
    return fetch


def _build_analyzer(
    settings: RuntimeConfig,
    client,
    photo_provider,
    *,
    positive: float | None = None,
    negative: float | None = None,
):
    config = settings.provider_config()
    if not config.api_key:
        return None
    positive = settings.positive if positive is None else positive
    negative = settings.negative if negative is None else negative
    if settings.provider == "alibaba":
        return AlibabaAdapter(
            client, config.api_key, config.endpoint, config.model,
            positive=positive, negative=negative,
        ).analyzer(photo_provider)
    return TypeSafeAdapter(
        client, config.api_key, endpoint=config.endpoint, model=config.model,
        positive=positive, negative=negative,
    ).analyzer(photo_provider)
