"""Phân tích một lần chạy đã mở trên bằng chứng đã lưu."""

import json
from pathlib import Path

from h4wk.analysis.models import AnalysisResult
from h4wk.analysis.run_images import prepare_run_images
from h4wk.analysis.runner import analyze_v2
from h4wk.collectors.models import Normalized
from h4wk.core.entities import load_snapshot
from h4wk.evidence.catalog import RunCatalog
from h4wk.evidence.verify import FileStatus, verify
from h4wk.evidence.writer import sha256_file
from h4wk.media.run import RunEvidence
from h4wk.media.timeline import Timeline


def _read_verified_run(
    run_dir: Path, capture_dir: Path, catalog: RunCatalog
) -> tuple[RunEvidence, Timeline]:
    expected_root = (catalog.root / "videos").resolve()
    capture_dir = capture_dir.resolve()
    run_dir = run_dir.resolve()
    if capture_dir.parent.name != "captures":
        raise ValueError("Invalid analysis identity path")
    video_id = capture_dir.parent.parent.name
    if capture_dir.parent.parent != expected_root / video_id:
        raise ValueError("Invalid analysis identity path")
    if not run_dir.name.startswith("r_"):
        raise ValueError("Invalid analysis identity path")
    if capture_dir != expected_root / video_id / "captures" / capture_dir.name:
        raise ValueError("Invalid analysis identity path")
    if run_dir != expected_root / video_id / "runs" / run_dir.name:
        raise ValueError("Invalid analysis identity path")
    try:
        if any(item.status != FileStatus.OK for item in verify(capture_dir)):
            raise ValueError("Invalid capture files")
        normalized = Normalized.model_validate_json((capture_dir / "normalized.json").read_bytes())
        entries = json.loads((run_dir / ".media-files.json").read_text(encoding="utf-8"))
        if (
            not isinstance(entries, dict)
            or not {
                "evidence.json",
                "timeline.json",
                "ocr.json",
            }
            <= entries.keys()
        ):
            raise ValueError("Invalid media files")
        for name, item in entries.items():
            path = (run_dir / name).resolve()
            if (
                not path.is_relative_to(run_dir)
                or not path.is_file()
                or path.stat().st_size != item["bytes"]
                or sha256_file(path) != item["sha256"]
            ):
                raise ValueError("Invalid media files")
        evidence = RunEvidence.model_validate_json((run_dir / "evidence.json").read_bytes())
        timeline = Timeline.model_validate_json((run_dir / "timeline.json").read_bytes())
    except OSError as exc:
        raise ValueError("Invalid analysis files") from exc
    run_id = run_dir.name
    if (
        normalized.video is None
        or normalized.video.id != video_id
        or (evidence.video_id, evidence.capture, evidence.run_id)
        != (video_id, capture_dir.name, run_id)
        or (timeline.video_id, timeline.capture) != (video_id, capture_dir.name)
    ):
        raise ValueError("Invalid analysis identity")
    return evidence, timeline


def analyze_run(
    catalog: RunCatalog,
    capture_dir: Path,
    run_dir: Path,
    entity_fingerprint: str,
    *,
    provider_list,
    embedder,
) -> AnalysisResult:
    """Dựng AnalysisResult từ snapshot của run; không gọi lại nguồn thu."""
    evidence, timeline = _read_verified_run(run_dir, capture_dir, catalog)
    snapshot = load_snapshot(entity_fingerprint)
    if not isinstance(snapshot, list):
        raise ValueError("Invalid entity snapshot")
    entities, images, matches = prepare_run_images(
        evidence, capture_dir, run_dir, entity_fingerprint, embedder=embedder
    )
    data = Normalized.model_validate_json((capture_dir / "normalized.json").read_bytes())
    data.comments = catalog.run_comments(evidence.run_id)
    result = analyze_v2(evidence, data, timeline, entities, provider_list, images, matches)
    if result.run_id != evidence.run_id:
        raise ValueError("Analysis result does not match run")
    return result
