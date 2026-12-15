"""Điều phối phân tích bình luận ngoài giao dịch ghi."""

from collections.abc import Callable

from h4wk.alerts import service
from h4wk.monitor.comments import CommentClaim, MonitorComments


def process_one(
    store: MonitorComments, analyze: Callable[[CommentClaim], list[service.FindingInput]]
) -> bool:
    service.ensure_schema(store.engine)
    claim = store.claim()
    if claim is None:
        return False
    try:
        with store.engine.connect() as conn:
            version = service.version_in(conn, claim.video_id)
        findings = analyze(claim)
        with store.engine.begin() as conn:
            if not store.ack(claim, conn=conn):
                return False
            service.apply_comment(conn, claim.video_id, claim.comment_id, findings, version)
        return True
    except service.Changed:
        store.retry(claim)
        return False
    except Exception:
        store.retry(claim)
        raise
