import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import BaseModel

from h4wk.core import config
from h4wk.core.config import data_dir


class KeyInfo(BaseModel):
    set: bool
    masked: str | None
    origin: Literal["settings", "env"] | None


def _path():
    return data_dir() / "secrets.json"


def _load() -> dict[str, str]:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


@contextmanager
def _write_lock():
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path.with_suffix(".lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _save(values: dict[str, str]) -> None:
    path = _path()
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".secrets-", delete=False
    ) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(values, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def all_keys() -> dict[str, str]:
    return {**config.dotenv(), **_load()}


def get(name: str) -> str | None:
    return all_keys().get(name)


def put(name: str, value: str) -> None:
    with _write_lock():
        values = _load()
        values[name] = value
        _save(values)


def delete(name: str) -> bool:
    with _write_lock():
        values = _load()
        if values.pop(name, None) is None:
            return False
        _save(values)
        return True


def mask(value: str) -> str:
    return f"{value[:4]}…{value[-4:]}" if len(value) >= 12 else "…" + value[-2:]


def info(name: str) -> KeyInfo:
    stored = _load().get(name)
    if stored:
        return KeyInfo(set=True, masked=mask(stored), origin="settings")
    env = config.dotenv().get(name)
    if env:
        return KeyInfo(set=True, masked=mask(env), origin="env")
    return KeyInfo(set=False, masked=None, origin=None)
