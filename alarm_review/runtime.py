"""Runtime assembly for the local client application."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import httpx
import yaml

from .crip import CripAdapter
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
    positive: float = 0.7
    negative: float = 0.3
    database: Path = Path(".data/reviews.sqlite3")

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
        return cls(
            str(platform.get("base_url") or ""),
            str(platform.get("username") or "admin"),
            secret(platform.get("password"), platform.get("password_env", "CRIP_PASSWORD")),
            str(platform.get("fingerprint") or os.getenv("CRIP_FINGERPRINT", "7E#2p9!kLmNqR$sT&vWxYz@2024")),
            secret(ai.get("api_key"), ai.get("api_key_env", "TYPESAFE_API_KEY")),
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
            float(os.getenv("TYPESAFE_POSITIVE_THRESHOLD", "0.7")),
            float(os.getenv("TYPESAFE_NEGATIVE_THRESHOLD", "0.3")),
            Path(os.getenv("ALARM_REVIEW_DATABASE", str(Path(os.getenv("LOCALAPPDATA", ".data")) / "AlarmReview" / "reviews.sqlite3"))),
        )


def from_environment(store: LocalStore) -> Runtime | None:
    """Build the configured runtime without making a network request."""
    base = os.getenv("CRIP_URL")
    username = os.getenv("CRIP_USER")
    password = os.getenv("CRIP_PASSWD")
    api_key = os.getenv("TYPESAFE_API_KEY")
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
    typesafe = TypeSafeAdapter(
        client,
        api_key,
        positive=float(os.getenv("TYPESAFE_POSITIVE_THRESHOLD", "0.7")),
        negative=float(os.getenv("TYPESAFE_NEGATIVE_THRESHOLD", "0.3")),
    )
    review = ReviewService(store, typesafe.analyzer(crip.image))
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
    if analyzer is None and settings.typesafe_key:
        typesafe = TypeSafeAdapter(client, settings.typesafe_key, positive=settings.positive, negative=settings.negative)
        analyzer = typesafe.analyzer(crip.image)
    return Runtime(crip=crip, review=ReviewService(store, analyzer), client=client)


