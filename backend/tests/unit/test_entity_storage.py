from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from h4wk.core.db import get_engine
from h4wk.core.entities import (
    add_entity,
    load_entities,
    load_snapshot,
    snapshot_entities,
    update_entity,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"sample"


def test_snapshot_survives_profile_and_ref_changes(client: TestClient, data_dir: Path) -> None:
    assert client.post("/api/entities", json={"name": "A"}).status_code == 201
    ref = client.post("/api/entities/e_01/refs/face", content=PNG).json()
    fingerprint = snapshot_entities()
    assert snapshot_entities() == fingerprint
    snapshot = load_snapshot(fingerprint)
    assert snapshot[0]["entity"]["name"] == "A"
    image = snapshot[0]["refs"]["face"][0]
    assert (data_dir / image["path"]).read_bytes() == PNG
    assert client.delete(ref["url"]).status_code == 204
    assert client.patch("/api/entities/e_01", json={"name": "B"}).status_code == 200
    assert snapshot_entities() != fingerprint
    assert load_snapshot(fingerprint) == snapshot
    assert (data_dir / image["path"]).read_bytes() == PNG
    assert len(list((data_dir / "entity-snapshot-images").iterdir())) == 1
    (data_dir / image["path"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="integrity"):
        load_snapshot(fingerprint)


def test_concurrent_creates_have_distinct_ids(data_dir: Path) -> None:
    engine = get_engine()

    def create(i: int) -> str:
        with Session(engine) as session:
            return add_entity(session, name=str(i), aliases=[], abbreviations=[]).id

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(create, range(20)))
    assert len(set(ids)) == 20
    assert len(load_entities()) == 20


def test_failed_update_rolls_back(data_dir: Path) -> None:
    with Session(get_engine()) as session:
        entity = add_entity(session, name="A", aliases=[], abbreviations=[])
        with pytest.raises(ValueError):
            update_entity(session, entity.id, name="")
    assert load_entities()[0].name == "A"


def test_update_rejects_id_change_without_changing_snapshot(
    client: TestClient, data_dir: Path
) -> None:
    assert client.post("/api/entities", json={"name": "A"}).status_code == 201
    ref = client.post("/api/entities/e_01/refs/face", content=PNG).json()
    fingerprint = snapshot_entities()
    before = load_snapshot(fingerprint)
    with Session(get_engine()) as session:
        with pytest.raises(ValueError, match="id"):
            update_entity(session, "e_01", id="e_02", name="B")
    assert [(e.id, e.name) for e in load_entities()] == [("e_01", "A")]
    assert client.get(ref["url"]).content == PNG
    assert snapshot_entities() == fingerprint
    assert load_snapshot(fingerprint) == before
    assert (data_dir / before[0]["refs"]["face"][0]["path"]).read_bytes() == PNG
