"""Runtime assembly for the local client application."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml

from .alibaba import AlibabaAdapter
from .crip import CripAdapter, CripError
from .review import ReviewService
from .storage import LocalStore
from .typesafe import TypeSafeAdapter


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
    typesafe_key: str
    provider: str = "typesafe"
    alibaba_key: str = ""
    alibaba_endpoint: str = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    alibaba_model: str = "qwen-vl-max"
    positive: float = 0.7
    negative: float = 0.3
    database: Path = Path(".data/reviews.sqlite3")

    def __post_init__(self):
        if self.provider not in {"typesafe", "alibaba"}:
            raise ValueError("Invalid review provider. Expected 'typesafe' or 'alibaba'")
        if self.provider == "alibaba":
            _validate_alibaba(self.alibaba_endpoint, self.alibaba_model)

    def with_overrides(self, *, provider: str | None = None, key: str | None = None,
                       endpoint: str | None = None, model: str | None = None) -> RuntimeConfig:
        values = {"provider": provider or self.provider}
        if key is not None:
            values["alibaba_key" if values["provider"] == "alibaba" else "typesafe_key"] = key
        if endpoint is not None:
            values["alibaba_endpoint"] = endpoint
        if model is not None:
            values["alibaba_model"] = model
        return replace(self, **values)

    @classmethod
    def from_file(cls, path: str | Path) -> RuntimeConfig:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        platform = raw.get("platform") or {}
        ai = raw.get("ai") or {}
        storage = raw.get("storage") or {}
        def secret(value, env_name):
            return str(value) if value else os.getenv(str(env_name), "")
        database = storage.get("database")
        if database:
            database = Path(os.path.expandvars(str(database)))
        else:
            directory = storage.get("directory") or os.getenv("LOCALAPPDATA")
            database = Path(os.path.expandvars(str(directory))) / "reviews.sqlite3" if directory else Path(".data/reviews.sqlite3")
        alibaba = raw.get("alibaba") or ai.get("alibaba") or {}
        provider = _setting(os.getenv("REVIEW_PROVIDER"), ai.get("provider", raw.get("provider")), "typesafe")
        alibaba_key = alibaba.get("key", ai.get("alibaba_key"))
        alibaba_key_env = alibaba.get("api_key_env", "ALIBABA_API_KEY")
        return cls(
            str(platform.get("base_url") or ""),
            str(platform.get("username") or "admin"),
            secret(platform.get("password"), platform.get("password_env", "CRIP_PASSWORD")),
            str(platform.get("fingerprint") or os.getenv("CRIP_FINGERPRINT", "7E#2p9!kLmNqR$sT&vWxYz@2024")),
            _secret_setting(ai.get("api_key"), ai.get("api_key_env", "TYPESAFE_API_KEY")),
            provider,
            _secret_setting(alibaba_key, alibaba_key_env),
            _setting(os.getenv("ALIBABA_ENDPOINT"), alibaba.get("endpoint"),
                     "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"),
            _setting(os.getenv("ALIBABA_MODEL"), alibaba.get("model"), "qwen-vl-max"),
            float(ai.get("positive_threshold", "0.7")),
            float(ai.get("negative_threshold", "0.3")),
            database,
        )

    @classmethod
    def from_env(cls) -> RuntimeConfig:
        return cls(
            os.getenv("CRIP_URL", os.getenv("CRIP_BASE_URL", "")),
            os.getenv("CRIP_USER", os.getenv("CRIP_USERNAME", "admin")),
            os.getenv("CRIP_PASSWD", os.getenv("CRIP_PASSWORD", "")),
            os.getenv("CRIP_FINGERPRINT", "7E#2p9!kLmNqR$sT&vWxYz@2024"),
            os.getenv("TYPESAFE_API_KEY", ""),
            os.getenv("REVIEW_PROVIDER", "typesafe"),
            os.getenv("ALIBABA_API_KEY", ""),
            os.getenv("ALIBABA_ENDPOINT", "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"),
            os.getenv("ALIBABA_MODEL", "qwen-vl-max"),
            float(os.getenv("TYPESAFE_POSITIVE_THRESHOLD", "0.7")),
            float(os.getenv("TYPESAFE_NEGATIVE_THRESHOLD", "0.3")),
            Path(os.getenv("ALARM_REVIEW_DATABASE", str(Path(os.getenv("LOCALAPPDATA", ".data")) / "AlarmReview" / "reviews.sqlite3"))),
        )


def from_environment(store: LocalStore) -> Runtime | None:
    """Build the configured runtime without making a network request."""
    base = os.getenv("CRIP_URL")
    username = os.getenv("CRIP_USER")
    password = os.getenv("CRIP_PASSWD")
    provider = os.getenv("REVIEW_PROVIDER", "typesafe")
    api_key = os.getenv("ALIBABA_API_KEY" if provider == "alibaba" else "TYPESAFE_API_KEY")
    if not all((base, username, password, api_key)):
        return None

    class Config:
        pass

    config = Config()
    config.base = base
    config.username = username
    config.password = password
    config.fingerprint_key = os.getenv("CRIP_FINGERPRINT", "")
    client = httpx.AsyncClient(timeout=30, trust_env=False)
    crip = CripAdapter(config, client)
    settings = RuntimeConfig.from_env()
    analyzer = _build_analyzer(settings, client, _photo_provider(crip))
    review = ReviewService(store, analyzer)
    return Runtime(crip=crip, review=review, client=client)


def create_runtime(config: RuntimeConfig | None = None, *, client=None, analyzer=None) -> Runtime:
    settings = config or RuntimeConfig.from_env()
    if client is None:
        client = httpx.AsyncClient(timeout=30, trust_env=False)
    class Config:
        pass
    platform = Config()
    platform.base = settings.base
    platform.username = settings.username
    platform.password = settings.password
    platform.fingerprint_key = settings.fingerprint_key
    crip = CripAdapter(platform, client)
    store = LocalStore(settings.database)
    if analyzer is None:
        analyzer = _build_analyzer(settings, client, _photo_provider(crip))
    return Runtime(crip=crip, review=ReviewService(store, analyzer), client=client)


def _setting(environment: str | None, configured: object, default: str) -> str:
    if environment is not None:
        return environment
    if configured not in (None, ""):
        return str(configured)
    return default


def _secret_setting(configured: object, environment_name: str) -> str:
    return _setting(os.getenv(environment_name), configured, "")


def _validate_alibaba(endpoint: str, model: str) -> None:
    if any(character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in endpoint):
        raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL")
    if "\\" in endpoint:
        raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL")
    try:
        parsed = urlparse(endpoint)
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL") from None
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Invalid Alibaba endpoint. Expected an http(s) URL")
    if not model.strip() or any(ord(character) < 0x20 or ord(character) == 0x7F for character in model):
        raise ValueError("Invalid Alibaba model. It must not be empty")


def _photo_provider(crip: CripAdapter):
    async def fetch(alarm) -> bytes:
        if not alarm.image_url:
            raise CripError("CRIP_IMAGE_URL_INVALID")
        return await crip.image(alarm.image_url)

    return fetch


def _build_analyzer(settings: RuntimeConfig, client, photo_provider):
    if settings.provider == "alibaba":
        if not settings.alibaba_key:
            return None
        return AlibabaAdapter(client, settings.alibaba_key, settings.alibaba_endpoint,
                              settings.alibaba_model).analyzer(photo_provider)
    if not settings.typesafe_key:
        return None
    typesafe = TypeSafeAdapter(client, settings.typesafe_key, positive=settings.positive,
                               negative=settings.negative)
    return typesafe.analyzer(photo_provider)


