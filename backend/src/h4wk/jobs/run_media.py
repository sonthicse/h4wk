"""Mở run và xử lý media riêng cho bản thu đã lưu."""

import json
from pathlib import Path

from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.models import FileEntry
from h4wk.evidence.writer import sha256_file
from h4wk.media.run import RunEvidence, process_capture
from h4wk.media.timeline import Timeline


def run_media(
    catalog: RunCatalog,
    capture_dir: Path,
    run_id: str,
    entity_fingerprint: str,
    model: str,
    question: str,
    config: dict,
    *,
    worker,
) -> tuple[Path, int]:
    capture_dir = capture_dir.resolve()
    catalog.register_capture(capture_dir)
    video = capture_dir.parent.parent.name
    version = catalog.start_run(
        video, capture_dir.name, run_id, entity_fingerprint, model, question, config
    )
    target = capture_dir.parent.parent / "runs" / run_id
    if not target.exists():
        process_capture(capture_dir, run_id, worker=worker)
    root = target.resolve()
    if root != target.parent.resolve() / run_id:
        raise ValueError("Invalid media directory")
    entries = json.loads((root / ".media-files.json").read_text(encoding="utf-8"))
    if (
        not isinstance(entries, dict)
        or not {"evidence.json", "timeline.json", "ocr.json"} <= entries.keys()
    ):
        raise ValueError("Invalid media files")
    for name, value in entries.items():
        path = (root / name).resolve()
        entry = FileEntry.model_validate(value)
        if (
            not path.is_relative_to(root)
            or not path.is_file()
            or path.stat().st_size != entry.bytes
            or sha256_file(path) != entry.sha256
        ):
            raise ValueError("Invalid media files")
    evidence = RunEvidence.model_validate_json((root / "evidence.json").read_bytes())
    timeline = Timeline.model_validate_json((root / "timeline.json").read_bytes())
    if (evidence.video_id, evidence.capture, evidence.run_id) != (
        video,
        capture_dir.name,
        run_id,
    ) or (timeline.video_id, timeline.capture) != (video, capture_dir.name):
        raise ValueError("Invalid media identity")
    for item in evidence.items:
        if item.kind in ("frame", "ocr"):
            source = capture_dir if item.start is None else root
            path = (source / item.frame).resolve()
            if (
                not path.is_relative_to(source.resolve())
                or not path.is_file()
                or (source == root and item.frame not in entries)
            ):
                raise ValueError("Invalid evidence file")
    for thumb in timeline.thumbnails:
        path = (capture_dir / thumb.file).resolve()
        if not path.is_relative_to(capture_dir) or not path.is_file():
            raise ValueError("Invalid timeline file")
    for segment in timeline.segments:
        for frame in [*segment.frames, *segment.ocr]:
            path = (root / frame.frame).resolve()
            if not path.is_relative_to(root) or not path.is_file() or frame.frame not in entries:
                raise ValueError("Invalid timeline file")
    return target, version
