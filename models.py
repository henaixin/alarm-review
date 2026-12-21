from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
Verdict = Literal["positive", "negative", "uncertain"]


class Search(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)
    max_pages: int = Field(default=500, ge=1, le=1000)
    start_date: str | None = None
    end_date: str | None = None
    camera: str | None = None
    algorithm: str | None = None
    algorithm_id: str | None = None
    algorithm_name: str | None = None
    task: str | None = None
    task_id: str | None = None
    task_name: str | None = None
    log_type: Literal["video", "image"] | None = None

    @field_validator("start_date", "end_date")
    @classmethod
    def validate_date(cls, value):
        if (
            value is not None
            and datetime.strptime(value, DATE_FORMAT).strftime(DATE_FORMAT) != value
        ):
            raise ValueError("Use YYYY-MM-DD HH:MM:SS")
        return value

    @model_validator(mode="after")
    def validate_range(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("Invalid date range")
        return self


class Review(BaseModel):
    verdict: Verdict
    note: str = Field(default="", max_length=2000)


class ProviderUpdate(BaseModel):
    api_key: str = ""
    model: str
    endpoint: str


class ConfigUpdate(BaseModel):
    provider: Literal["typesafe", "alibaba"]
    providers: dict[str, ProviderUpdate]
