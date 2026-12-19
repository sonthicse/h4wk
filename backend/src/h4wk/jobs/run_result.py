"""Công bố và áp dụng kết quả phân tích đã dựng sẵn."""

import os
import tempfile
from pathlib import Path

from sqlalchemy import text

from h4wk.alerts import service
from h4wk.analysis.models import AnalysisResult
from h4wk.evidence.catalog import RunCatalog


def publish_result(
    catalog: RunCatalog,
    result: AnalysisResult,
    *,
    complete: bool,
    media_files: list[str],
) -> None:
    if not isinstance(result, AnalysisResult) or result.run_id.startswith("r_") is False:
        raise ValueError("Invalid analysis result")
    if type(complete) is not bool or not isinstance(media_files, list):
        raise ValueError("Invalid result publication")
    if len(set(media_files)) != len(media_files) or "analysis.json" in media_files:
        raise ValueError("Invalid run files")
    with catalog.engine.connect() as conn:
        row = conn.execute(
            text("SELECT video_id, status, files FROM catalog_runs WHERE id=:id"),
            {"id": result.run_id},
        ).first()
    if row is None or row.status not in ("running", "draft", "partial"):
        raise ValueError("Run cannot be published")
    root = catalog.root / "videos" / row.video_id / "runs" / result.run_id
    resolved_root = root.resolve()
    if resolved_root != root or not root.is_dir():
        raise ValueError("Invalid run directory")
    result_path = root / "analysis.json"
    if result_path.resolve().parent != resolved_root:
        raise ValueError("Invalid analysis path")
    payload = result.model_dump_json().encode("utf-8")
    if result_path.exists():
        if result_path.read_bytes() != payload:
            raise ValueError("Analysis result already published with different contents")
    else:
        temp_name = None
        try:
            try:
                with tempfile.NamedTemporaryFile(
                    dir=root, prefix=".analysis-", delete=False
                ) as stream:
                    temp_name = stream.name
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
            except OSError:
                if temp_name is not None:
                    Path(temp_name).unlink(missing_ok=True)
                raise
            try:
                os.link(temp_name, result_path)
            except FileExistsError:
                if result_path.read_bytes() != payload:
                    raise ValueError(
                        "Analysis result already published with different contents"
                    ) from None
        finally:
            if temp_name is not None:
                Path(temp_name).unlink(missing_ok=True)
    catalog.finish_run(
        result.run_id, "draft" if complete else "partial", [*media_files, "analysis.json"]
    )


def apply_result(
    catalog: RunCatalog,
    video_id: str,
    run_id: str,
    expected_version: int,
) -> None:
    # Bản tham chiếu bất biến sau finish_run; catalog xác minh đúng bytes trước khi trả.
    payload = catalog.read_run_file(run_id, "analysis.json", video_id=video_id)
    result = AnalysisResult.model_validate_json(payload)
    if result.run_id != run_id:
        raise ValueError("Analysis result run mismatch")
    findings = []
    for item in result.findings:
        finding = item.input.model_copy(update={"run_id": run_id})
        if finding.source_kind == "comment":
            quote = next(
                (ref.quote for ref in item.evidence if ref.id == f"comment:{finding.source_id}"),
                None,
            )
            ref = service.CommentRef(
                video_id=video_id, comment_id=finding.source_id, version=run_id, kind="run"
            )
            finding = finding.model_copy(update={"quote": quote, "comment_ref": ref})
        findings.append(finding)

    def apply_alert(conn, actual_video, alert_version, *, complete):
        if actual_video != video_id:
            raise ValueError("Analysis result video mismatch")
        service.apply_in(conn, actual_video, findings, alert_version, complete=complete)

    catalog.apply_run(run_id, expected_version, apply_alert)


def discard_result(catalog: RunCatalog, run_id: str) -> None:
    catalog.discard_run(run_id)
