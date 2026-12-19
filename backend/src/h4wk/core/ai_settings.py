import json
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Field as SqlField
from sqlmodel import Session, SQLModel

from h4wk.analysis import providers as adapter
from h4wk.core import secrets
from h4wk.core.db import as_aware, get_engine
from h4wk.core.types import Contract


class ProviderSettings(Contract):
    provider: Literal["onejev", "jev"]
    enabled: bool
    endpoint: str

    @model_validator(mode="after")
    def valid_endpoint(self):
        if self.provider == "onejev":
            if not self.enabled and not self.endpoint:
                return self
            try:
                adapter._local_url(self.endpoint)
            except (ValueError, OSError):
                raise ValueError(
                    "Enter a local or LAN OneJev URL with the exact /v1/systemone path"
                ) from None
        elif self.endpoint:
            raise ValueError("Jev endpoint must be empty")
        return self


class AISettings(Contract):
    providers: list[ProviderSettings] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def unique_providers(self):
        if {p.provider for p in self.providers} != {"onejev", "jev"}:
            raise ValueError("Both providers are required exactly once")
        return self


class AISettingsRow(SQLModel, table=True):
    __tablename__ = "ai_settings"
    id: int = SqlField(default=1, primary_key=True)
    data: str


class AICooldownRow(SQLModel, table=True):
    __tablename__ = "ai_cooldowns"
    provider: str = SqlField(primary_key=True)
    paused_until: datetime


DEFAULT = AISettings(
    providers=[
        ProviderSettings(
            provider="onejev",
            enabled=True,
            endpoint="http://localhost:8000/v1/systemone",
        ),
        ProviderSettings(provider="jev", enabled=False, endpoint=""),
    ]
)


def read_saved(value: str) -> AISettings:
    """Đổi URL gốc trong cấu hình cũ đã lưu; không áp dụng cho đầu vào API mới."""
    data = json.loads(value)
    if isinstance(data, dict) and isinstance(data.get("providers"), list):
        for provider in data["providers"]:
            if not isinstance(provider, dict):
                continue
            provider.pop("images", None)
            provider.pop("model", None)
            endpoint = provider.get("endpoint")
            if provider.get("provider") == "onejev" and isinstance(endpoint, str) and endpoint:
                path = urlsplit(endpoint)
                if path.path in ("", "/") and not path.query and not path.fragment:
                    provider["endpoint"] = endpoint.rstrip("/") + "/v1/systemone"
    return AISettings.model_validate(data)


def load() -> AISettings:
    with Session(get_engine()) as session:
        row = session.get(AISettingsRow, 1)
        return read_saved(row.data) if row else DEFAULT.model_copy(deep=True)


def save(value: AISettings) -> None:
    stmt = insert(AISettingsRow).values(id=1, data=value.model_dump_json())
    with Session(get_engine()) as session:
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=[AISettingsRow.id], set_={"data": stmt.excluded.data}
            )
        )
        session.commit()


def providers(settings: AISettings | None = None) -> list[adapter.Provider]:
    with Session(get_engine()) as session:
        pauses = {name: session.get(AICooldownRow, name) for name in ("onejev", "jev")}
        now = datetime.now(UTC)
        return [
            adapter.Provider(
                **p.model_dump(),
                model="jev-latest",
                paused=bool(pauses[p.provider] and as_aware(pauses[p.provider].paused_until) > now),
                secret=secrets.get("TYPESAFE_API_KEY") if p.provider == "jev" else None,
            )
            for p in (settings if settings is not None else load()).providers
        ]


def update_cooldowns(attempts: list[dict]) -> None:
    with Session(get_engine()) as session:
        for attempt in attempts:
            name = attempt.get("provider")
            if name not in ("onejev", "jev"):
                continue
            until = attempt.get("paused_until")
            if until:
                parsed = datetime.fromisoformat(until)
                if parsed.tzinfo is None:
                    raise ValueError("Cooldown must include timezone")
                stmt = insert(AICooldownRow).values(
                    provider=name, paused_until=parsed.astimezone(UTC)
                )
                session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=[AICooldownRow.provider],
                        set_={
                            "paused_until": func.max(
                                AICooldownRow.paused_until, stmt.excluded.paused_until
                            )
                        },
                    )
                )
        session.commit()
