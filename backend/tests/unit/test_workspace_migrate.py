import json
from datetime import datetime

from sqlmodel import Session

from h4wk.core.db import WatchItemRow, get_engine
from h4wk.core.entities import load_entities
from h4wk.core.types import VN_TZ
from h4wk.core.workspace import init_workspace


def test_init_adds_no_entity_or_channel(data_dir, config_dir):
    init_workspace(data_dir, config_dir)
    assert load_entities() == []


def test_init_leaves_old_entities_and_watchlist_untouched(data_dir, config_dir):
    data_dir.mkdir(parents=True)
    old = [{"id": "e_01", "name": "Nguyễn Văn A", "aliases": ["Ông A"], "abbreviations": []}]
    (data_dir / "entities.json").write_text(json.dumps(old), encoding="utf-8")
    with Session(get_engine(data_dir)) as s:
        s.add(
            WatchItemRow(
                id="w_002",
                channel_id="UC123",
                handle="@kenh",
                title="Kênh",
                level="metadata",
                initialized=True,
                created_at=datetime(2026, 11, 1, tzinfo=VN_TZ),
            )
        )
        s.commit()

    for _ in range(2):
        init_workspace(data_dir, config_dir)

    assert not (config_dir / "entities.toml").exists()
    assert (data_dir / "entities.json").is_file()
    assert not (data_dir / "entities.json.migrated").exists()
    assert load_entities() == []
    assert not (config_dir / "watchlist.toml").exists()
    with Session(get_engine(data_dir)) as session:
        assert session.get(WatchItemRow, "w_002").initialized
