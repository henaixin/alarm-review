import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = "alarm-review-demo/0.1"
MODEL = "jev-1.14.0"
# App constant copied verbatim from ../../src/coglink/actions/crip_call.py:32 (not a credential).
FINGERPRINT_SECRET = "7E#2p9!kLmNqR$sT&vWxYz@2024"


@dataclass(frozen=True)
class Config:
    base: str = "http://172.19.11.152:8081"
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

    def __post_init__(self):
        if not 0 <= self.negative < self.positive <= 1:
            raise ValueError("Invalid TypeSafe thresholds")

    @property
    def crip_configured(self):
        return bool(self.username and self.password and self.fingerprint_key)
