import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
UA = "alarm-review-demo/0.1"
MODEL = "jev-1.14.0"
# App constant, kept in sync with coglink crip_call.py (not a credential).
FINGERPRINT_SECRET = "7E#2p9!kLmNqR$sT&vWxYz@2024"


@dataclass(frozen=True)
class Config:
    base: str = field(
        default_factory=lambda: os.getenv("CRIP_BASE_URL", "http://172.19.11.152:8081")
    )
    username: str = field(default_factory=lambda: os.getenv("CRIP_USERNAME", "admin"), repr=False)
    password: str = field(default_factory=lambda: os.getenv("CRIP_PASSWORD", ""), repr=False)
    fingerprint_key: str = field(default=FINGERPRINT_SECRET, repr=False)
    typesafe_key: str = field(default_factory=lambda: os.getenv("TYPESAFE_API_KEY", ""), repr=False)
    positive: float = field(
        default_factory=lambda: float(os.getenv("TYPESAFE_POSITIVE_THRESHOLD", "0.7"))
    )
    negative: float = field(
        default_factory=lambda: float(os.getenv("TYPESAFE_NEGATIVE_THRESHOLD", "0.3"))
    )
    database: Path = ROOT / ".data" / "reviews.sqlite3"

    @classmethod
    def from_file(cls, path: str | Path) -> "Config":
        """Load configuration from YAML, with environment references for secrets."""
        source = Path(path)
        raw = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
        platform = raw.get("platform") or {}
        ai = raw.get("ai") or {}
        storage = raw.get("storage") or {}

        def secret(value, env_name):
            if value:
                return str(value)
            return os.getenv(str(env_name), "") if env_name else ""

        database = storage.get("database")
        if database:
            database = Path(os.path.expandvars(str(database)))
        else:
            directory = storage.get("directory")
            database = (
                Path(os.path.expandvars(str(directory))) / "reviews.sqlite3"
                if directory
                else cls().database
            )
        return cls(
            base=str(platform.get("base_url") or cls().base),
            username=str(platform.get("username") or os.getenv("CRIP_USERNAME", "admin")),
            password=secret(
                platform.get("password"), platform.get("password_env", "CRIP_PASSWORD")
            ),
            typesafe_key=secret(ai.get("api_key"), ai.get("api_key_env", "TYPESAFE_API_KEY")),
            positive=float(
                ai.get("positive_threshold", os.getenv("TYPESAFE_POSITIVE_THRESHOLD", "0.7"))
            ),
            negative=float(
                ai.get("negative_threshold", os.getenv("TYPESAFE_NEGATIVE_THRESHOLD", "0.3"))
            ),
            database=database,
        )

    def __post_init__(self):
        if not 0 <= self.negative < self.positive <= 1:
            raise ValueError("Invalid TypeSafe thresholds")

    @property
    def crip_configured(self):
        return bool(self.username and self.password and self.fingerprint_key)
