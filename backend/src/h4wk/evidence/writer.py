import fcntl
import hashlib
import os
import shutil
import tempfile
from datetime import datetime, timedelta
from importlib.metadata import version
from pathlib import Path

from h4wk.collectors.models import Normalized
from h4wk.core.types import VN_TZ, CollectLevel
from h4wk.evidence.models import FileEntry, Manifest, SourceCall, Trigger

TMP_PREFIX = ".tmp-"
CAPTURE_TS_FORMAT = "%Y%m%dT%H%M%S"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def list_captures(captures_dir: Path) -> list[str]:
    if not captures_dir.is_dir():
        return []
    return sorted(
        p.name for p in captures_dir.iterdir() if p.is_dir() and not p.name.startswith(TMP_PREFIX)
    )


def lock_readonly(path: Path) -> None:
    for root, dirs, files in os.walk(path, topdown=False):
        for f in files:
            os.chmod(Path(root) / f, 0o444)
        for d in dirs:
            os.chmod(Path(root) / d, 0o555)
    os.chmod(path, 0o555)


class CaptureWriter:
    def __init__(
        self,
        captures_dir: Path,
        *,
        source_url: str,
        collector: str,
        trigger: Trigger,
        level: CollectLevel | str,
        now: datetime | None = None,
    ) -> None:
        self.captures_dir = captures_dir
        self.source_url = source_url
        self.collector = collector
        self.trigger = trigger
        self.level = level
        self.collected_at = (now or datetime.now(VN_TZ)).astimezone(VN_TZ)
        captures_dir.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix=TMP_PREFIX, dir=captures_dir))

    def workdir(self, provider: str) -> Path:
        d = self.tmp / "sources" / provider
        d.mkdir(parents=True, exist_ok=True)
        return d

    def abort(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def finalize(self, normalized: Normalized, source_calls: list[SourceCall]) -> Path:
        try:
            (self.tmp / "normalized.json").write_text(
                normalized.model_dump_json(indent=2), encoding="utf-8"
            )
            files = {
                p.relative_to(self.tmp).as_posix(): FileEntry(
                    sha256=sha256_file(p), bytes=p.stat().st_size
                )
                for p in sorted(self.tmp.rglob("*"))
                if p.is_file()
            }
            with (self.captures_dir.parent / ".capture.lock").open("a", encoding="utf-8") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                previous = list_captures(self.captures_dir)
                timestamp = self.collected_at
                if previous and timestamp.strftime(CAPTURE_TS_FORMAT) <= previous[-1]:
                    # ID theo thứ tự công bố; manifest vẫn giữ giờ thu thực tế.
                    timestamp = datetime.strptime(previous[-1], CAPTURE_TS_FORMAT) + timedelta(
                        seconds=1
                    )
                target = self.captures_dir / timestamp.strftime(CAPTURE_TS_FORMAT)
                manifest = Manifest.model_validate(
                    {
                        "schema": "h4wk.manifest/1",
                        "source_url": self.source_url,
                        "collected_at": self.collected_at,
                        "collector": self.collector,
                        "trigger": self.trigger,
                        "level": self.level,
                        "tool_version": f"h4wk {version('h4wk')}",
                        "sources": source_calls,
                        "files": files,
                        "previous_capture": previous[-1] if previous else None,
                    }
                )
                (self.tmp / "manifest.json").write_text(
                    manifest.model_dump_json(indent=2), encoding="utf-8"
                )
                os.rename(self.tmp, target)
        except BaseException:
            self.abort()
            raise
        lock_readonly(target)
        return target
