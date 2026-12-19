import fcntl
import hashlib
import json
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, Field
from sqlmodel import Session, select

from h4wk.core.config import data_dir
from h4wk.core.db import EntityRow, EntitySnapshotRow, get_engine
from h4wk.core.types import VN_TZ, Contract, VnDatetime


class Entity(Contract):
    id: str = Field(pattern=r"^e_\d{2,}$")
    name: str = Field(min_length=1)
    aliases: list[str] = []
    abbreviations: list[str] = []
    description: str | None = None
    kind: Literal["person", "organization"] | None = None


def _unique_ids(items: list[Entity]) -> list[Entity]:
    ids = [e.id for e in items]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate entity id")
    return items


class EntitiesConfig(Contract):
    entities: Annotated[list[Entity], AfterValidator(_unique_ids)] = []


def _entity(row: EntityRow) -> Entity:
    if row.data is None:
        return Entity(id=row.id, name=row.name)
    return Entity.model_validate_json(row.data)


def load_entities() -> list[Entity]:
    with Session(get_engine()) as session:
        return [
            _entity(row) for row in session.exec(select(EntityRow).order_by(EntityRow.id)).all()
        ]


@contextmanager
def _refs_lock() -> Iterator[None]:
    root = data_dir()
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".entity-refs.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def add_entity(
    session: Session,
    *,
    name: str,
    aliases: list[str],
    abbreviations: list[str],
    description: str | None = None,
    kind: Literal["person", "organization"] | None = None,
) -> Entity:
    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        rows = session.exec(select(EntityRow)).all()
        next_id = max((int(row.id[2:]) for row in rows), default=0) + 1
        entity = Entity(
            id=f"e_{next_id:02d}",
            name=name,
            aliases=aliases,
            abbreviations=abbreviations,
            description=description,
            kind=kind,
        )
        session.add(EntityRow(id=entity.id, name=entity.name, data=entity.model_dump_json()))
        session.commit()
        return entity
    except Exception:
        session.rollback()
        raise


class NotFound(LookupError):
    pass


class TooLarge(ValueError):
    pass


def get_entity(entity_id: str) -> Entity:
    for entity in load_entities():
        if entity.id == entity_id:
            return entity
    raise NotFound(entity_id)


def update_entity(session: Session, entity_id: str, **fields: object) -> Entity:
    if "id" in fields and fields["id"] != entity_id:
        raise ValueError("entity id cannot be changed")
    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        row = session.get(EntityRow, entity_id)
        if row is None:
            raise NotFound(entity_id)
        entity = Entity.model_validate({**_entity(row).model_dump(), **fields})
        row.name = entity.name
        row.data = entity.model_dump_json()
        session.add(row)
        session.commit()
        return entity
    except Exception:
        session.rollback()
        raise


RefKind = Literal["face", "image"]
MAX_REF_BYTES = 10 * 1024 * 1024
REF_FILE = re.compile(r"^[0-9a-f]{16}\.(jpg|png|webp)$")
_MAGIC = {b"\xff\xd8\xff": "jpg", b"\x89PNG\r\n\x1a\n": "png"}


class RefImage(Contract):
    kind: RefKind
    file: str
    bytes: int
    sha256: str
    uploaded_at: VnDatetime
    url: str


def refs_dir(entity_id: str, kind: RefKind) -> Path:
    return data_dir() / "entities" / entity_id / "refs" / kind


def _image_ext(data: bytes) -> str | None:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    for magic, ext in _MAGIC.items():
        if data.startswith(magic):
            return ext
    return None


def _ref(entity_id: str, kind: RefKind, path: Path) -> RefImage:
    data = path.read_bytes()
    return RefImage(
        kind=kind,
        file=path.name,
        bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        uploaded_at=datetime.fromtimestamp(path.stat().st_mtime, VN_TZ),
        url=f"/api/entities/{entity_id}/refs/{kind}/{path.name}",
    )


def list_refs(entity_id: str) -> dict[str, list[RefImage]]:
    get_entity(entity_id)
    out: dict[str, list[RefImage]] = {}
    for kind in ("face", "image"):
        d = refs_dir(entity_id, kind)
        files = sorted(p for p in d.iterdir() if REF_FILE.match(p.name)) if d.is_dir() else []
        out[kind] = [_ref(entity_id, kind, p) for p in files]
    return out


def add_ref(entity_id: str, kind: RefKind, data: bytes) -> RefImage:
    get_entity(entity_id)
    if len(data) > MAX_REF_BYTES:
        raise TooLarge(f"image is larger than {MAX_REF_BYTES // (1024 * 1024)} MB")
    ext = _image_ext(data)
    if ext is None:
        raise ValueError("only JPEG, PNG or WebP images are accepted")
    d = refs_dir(entity_id, kind)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{hashlib.sha256(data).hexdigest()[:16]}.{ext}"
    with _refs_lock():
        if not path.exists():
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
        return _ref(entity_id, kind, path)


def ref_path(entity_id: str, kind: RefKind, file: str) -> Path:
    get_entity(entity_id)
    path = refs_dir(entity_id, kind) / file
    if not REF_FILE.match(file) or not path.is_file():
        raise NotFound(f"{entity_id}/{kind}/{file}")
    return path


def ref_counts(entity_id: str) -> dict[str, int]:
    return {
        kind: sum(1 for p in d.iterdir() if REF_FILE.match(p.name)) if d.is_dir() else 0
        for kind in ("face", "image")
        for d in [refs_dir(entity_id, kind)]
    }


def delete_ref(entity_id: str, kind: RefKind, file: str) -> None:
    with _refs_lock():
        ref_path(entity_id, kind, file).unlink()


def snapshot_entities() -> str:
    with _refs_lock(), Session(get_engine()) as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        try:
            rows = session.exec(select(EntityRow).order_by(EntityRow.id)).all()
            snapshot = []
            for row in rows:
                entity = _entity(row)
                refs: dict[str, list[dict[str, str]]] = {"face": [], "image": []}
                for kind in ("face", "image"):
                    directory = refs_dir(entity.id, kind)
                    files = (
                        sorted(p for p in directory.iterdir() if REF_FILE.match(p.name))
                        if directory.is_dir()
                        else []
                    )
                    for path in files:
                        data = path.read_bytes()
                        digest = hashlib.sha256(data).hexdigest()
                        relative = Path("entity-snapshot-images") / digest
                        target = data_dir() / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if not target.exists():
                            with tempfile.NamedTemporaryFile(
                                dir=target.parent, delete=False
                            ) as tmp:
                                temp = Path(tmp.name)
                                try:
                                    tmp.write(data)
                                    tmp.flush()
                                    temp.replace(target)
                                finally:
                                    temp.unlink(missing_ok=True)
                        elif hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                            raise ValueError("snapshot image integrity failure")
                        refs[kind].append(
                            {"file": path.name, "sha256": digest, "path": relative.as_posix()}
                        )
                snapshot.append({"entity": entity.model_dump(mode="json"), "refs": refs})
            payload = json.dumps(
                snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            fingerprint = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            if session.get(EntitySnapshotRow, fingerprint) is None:
                session.add(EntitySnapshotRow(fingerprint=fingerprint, data=payload))
            session.commit()
            return fingerprint
        except Exception:
            session.rollback()
            raise


def load_snapshot(fingerprint: str) -> list[dict]:
    with Session(get_engine()) as session:
        row = session.get(EntitySnapshotRow, fingerprint)
        if row is None:
            raise NotFound(fingerprint)
        if hashlib.sha256(row.data.encode("utf-8")).hexdigest() != fingerprint:
            raise ValueError("snapshot integrity failure")
        snapshot = json.loads(row.data)
        for item in snapshot:
            for images in item["refs"].values():
                for image in images:
                    path = data_dir() / "entity-snapshot-images" / image["sha256"]
                    if image["path"] != path.relative_to(data_dir()).as_posix():
                        raise ValueError("snapshot image path integrity failure")
                    if hashlib.sha256(path.read_bytes()).hexdigest() != image["sha256"]:
                        raise ValueError("snapshot image integrity failure")
        return snapshot
