"""Đọc bằng chứng đã chốt của một run cụ thể."""

from dataclasses import dataclass

from pydantic import ValidationError

from h4wk.analysis.models import AnalysisResult
from h4wk.collectors.models import Comment, Video
from h4wk.evidence.catalog import RunCatalog
from h4wk.media.run import RunEvidence
from h4wk.media.timeline import Timeline


@dataclass(frozen=True)
class RunView:
    evidence: RunEvidence
    timeline: Timeline
    analysis: AnalysisResult
    comments: list[Comment]
    video: Video


def read_run_evidence(catalog: RunCatalog, video_id: str, run_id: str) -> RunView:
    """Trả dữ liệu đúng run đã công bố; không đọc raw media hoặc trạng thái mutable."""
    with catalog.engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT video_id, capture, status FROM catalog_runs WHERE id = ?", (run_id,)
        ).first()
    if row is None or row.video_id != video_id:
        raise ValueError("Unknown run")
    if row.status not in ("draft", "partial", "applied", "discarded"):
        raise ValueError("Run evidence is unavailable")
    try:
        capture = catalog.read_capture(video_id, row.capture)
        evidence = RunEvidence.model_validate_json(
            catalog.read_run_file(run_id, "evidence.json", video_id=video_id)
        )
        timeline = Timeline.model_validate_json(
            catalog.read_run_file(run_id, "timeline.json", video_id=video_id)
        )
        analysis = AnalysisResult.model_validate_json(
            catalog.read_run_file(run_id, "analysis.json", video_id=video_id)
        )
        comments = catalog.run_comments(run_id)
    except (OSError, ValidationError) as exc:
        raise ValueError("Invalid run evidence") from exc
    if (
        evidence.video_id != video_id
        or evidence.capture != row.capture
        or evidence.run_id != run_id
        or (timeline.video_id, timeline.capture) != (video_id, row.capture)
        or analysis.run_id != run_id
        or capture.video is None
        or capture.video.id != video_id
    ):
        raise ValueError("Invalid run identity")
    return RunView(evidence, timeline, analysis, comments, capture.video)
