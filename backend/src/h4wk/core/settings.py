from sqlmodel import Field, Session, SQLModel

from h4wk.core.config_models import SourcesConfig
from h4wk.core.db import get_engine

SOURCE_KEYS: dict[str, str | None] = {
    "ytdlp": None,
    "youtube_api": "YOUTUBE_API_KEY",
    "supadata": "SUPADATA_API_KEY",
    "apify": "APIFY_API_TOKEN",
    "transcriptapi": "TRANSCRIPTAPI_API_KEY",
}


class SourcesSettingsRow(SQLModel, table=True):
    __tablename__ = "sources_settings"
    id: int = Field(default=1, primary_key=True)
    data: str


def load_sources() -> SourcesConfig:
    engine = get_engine()
    SourcesSettingsRow.__table__.create(engine, checkfirst=True)
    with Session(engine) as session:
        row = session.get(SourcesSettingsRow, 1)
        return SourcesConfig.model_validate_json(row.data) if row else SourcesConfig()


def save_sources(cfg: SourcesConfig) -> None:
    engine = get_engine()
    SourcesSettingsRow.__table__.create(engine, checkfirst=True)
    with Session(engine) as session:
        session.add(SourcesSettingsRow(id=1, data=cfg.model_dump_json(by_alias=True)))
        session.commit()
