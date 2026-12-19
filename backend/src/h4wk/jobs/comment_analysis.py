"""Điều phối phân tích bình luận ngoài giao dịch ghi."""

from collections.abc import Callable
from time import monotonic

from h4wk.alerts import service
from h4wk.analysis.models import AnalysisResult
from h4wk.analysis.providers import ProviderFailure
from h4wk.monitor.comments import CommentClaim, MonitorComments

COMMENT_QUESTION_VERSION = "t012/1"


def _calls(calls: list[dict]) -> list[dict]:
    """Chỉ lưu trường vận hành đã biết; không lưu prompt, URL hay lỗi thô."""
    output = []
    for call in calls:
        attempts = call.get("attempts") or [call]
        for item in attempts:
            usage = item.get("usage") or {}
            model = item.get("model") or item.get("configured_model")
            output.append(
                {
                    "provider": item.get("provider"),
                    "model": model,
                    "requests": item.get("requests", int(not item.get("error"))),
                    "elapsed_ms": item.get("elapsed_ms"),
                    "usage": {
                        name: usage[name]
                        for name in ("input_tokens", "output_tokens")
                        if name in usage
                    },
                    "error": "AI provider request failed" if item.get("error") else None,
                }
            )
    return output


def process_one(
    store: MonitorComments,
    analyze: Callable[[CommentClaim], AnalysisResult | list[service.FindingInput]],
    *,
    retry_delay: int = 0,
) -> bool:
    service.ensure_schema(store.engine)
    claim = store.claim()
    if claim is None:
        return False
    started = monotonic()
    question = COMMENT_QUESTION_VERSION
    calls = []

    def record(conn, outcome, error=None):
        store.record_analysis(
            conn,
            claim,
            elapsed_ms=round((monotonic() - started) * 1000),
            question_version=question,
            calls=calls,
            outcome=outcome,
            error=error,
        )

    try:
        with store.engine.connect() as conn:
            version = service.version_in(conn, claim.video_id)
        ref = service.CommentRef(
            video_id=claim.video_id,
            comment_id=claim.comment_id,
            version=str(claim.version),
            kind="monitor",
            parent_id=claim.parent_id,
            parent_version=claim.parent_version,
        )
        result = analyze(claim)
        if isinstance(result, AnalysisResult):
            question = result.question_version
            calls = _calls(result.calls)
            inputs = [
                item.input.model_copy(update={"quote": claim.text}) for item in result.findings
            ]
        else:
            inputs = result
        findings = [f.model_copy(update={"comment_ref": ref}) for f in inputs]
        with store.engine.begin() as conn:
            if not store.ack(claim, conn=conn):
                record(conn, "stale")
                return False
            service.apply_comment(conn, claim.video_id, claim.comment_id, findings, version)
            record(conn, "applied")
        return True
    except service.Changed:
        store.retry(claim, delay=retry_delay)
        with store.engine.begin() as conn:
            record(conn, "stale")
        return False
    except Exception as exc:
        store.retry(claim, delay=retry_delay)
        if isinstance(exc, ProviderFailure):
            calls = _calls(exc.completed_calls + [{"attempts": exc.attempts, "error": True}])
        with store.engine.begin() as conn:
            record(
                conn,
                "failed",
                "No AI provider succeeded"
                if isinstance(exc, ProviderFailure)
                else "Comment analysis failed",
            )
        raise
