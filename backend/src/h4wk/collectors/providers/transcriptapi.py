import math
import re
from pathlib import Path
from typing import Any

import httpx2

from h4wk.collectors.base import (
    Blocked,
    FetchResult,
    Health,
    NotFound,
    QuotaExceeded,
    Transient,
    Unsupported,
)
from h4wk.collectors.models import Cap, Normalized, Transcript, TranscriptKind, TranscriptSegment
from h4wk.collectors.targets import VIDEO_ID, Target, TargetKind
from h4wk.core import secrets

API = "https://transcriptapi.com/api/v2/youtube/transcript"
LANGUAGE = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*")


def _error(status: int, body: Any) -> Exception:
    code = body.get("code") if isinstance(body, dict) else None
    if status == 404:
        if code in {"no_captions", "no_transcript_for_requested_languages"}:
            return Unsupported("TranscriptAPI captions unavailable")
        return NotFound("TranscriptAPI video unavailable")
    if status in {402, 429}:
        return QuotaExceeded("TranscriptAPI quota exceeded")
    if status in {408, 425} or status >= 500:
        return Transient("TranscriptAPI temporarily unavailable")
    return Blocked(f"TranscriptAPI request failed ({status})")


def _normalize(data: Any, video_id: str, language: str) -> Transcript:
    if not isinstance(data, dict) or data.get("video_id") != video_id:
        raise Transient("TranscriptAPI returned an invalid video ID")
    returned = data.get("language")
    if not isinstance(returned, str):
        raise Transient("TranscriptAPI returned an invalid language")
    auto = returned.lower().startswith("asr-")
    lang = returned[4:] if auto else returned
    if lang.lower() != language.lower():
        raise Unsupported("TranscriptAPI returned a different language")
    rows = data.get("transcript")
    if not isinstance(rows, list):
        raise Transient("TranscriptAPI returned an invalid transcript")
    segments = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise Transient("TranscriptAPI returned an invalid segment")
        start, duration = row.get("start"), row.get("duration")
        try:
            if any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
                for value in (start, duration)
            ) or not math.isfinite(start + duration):
                raise Transient("TranscriptAPI returned an invalid timestamp")
        except OverflowError:
            raise Transient("TranscriptAPI returned an invalid timestamp") from None
        segments.append(TranscriptSegment(start=start, end=start + duration, text=row["text"]))
    return Transcript(
        kind=TranscriptKind.AUTO if auto else TranscriptKind.UNKNOWN, lang=lang, segments=segments
    )


def fetch_transcript(
    video_id: str, language: str, token: str, *, client: httpx2.Client | None = None
) -> Transcript:
    if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id):
        raise Blocked("Invalid video ID")
    if not isinstance(language, str) or not LANGUAGE.fullmatch(language):
        raise Blocked("Invalid language")
    if not isinstance(token, str) or not token or any(not 33 <= ord(c) <= 126 for c in token):
        raise Blocked("Invalid TranscriptAPI token")
    own_client = client is None
    http = client or httpx2.Client()
    try:
        try:
            response = http.get(
                API,
                params={
                    "video_url": video_id,
                    "language": language,
                    "format": "json",
                    "include_timestamp": "true",
                },
                headers={"Authorization": f"Bearer {token}"},
                timeout=30,
                follow_redirects=False,
            )
        except httpx2.HTTPError:
            raise Transient("TranscriptAPI transport error") from None
        try:
            body = response.json()
        except ValueError:
            body = None
        if response.status_code != 200:
            error = _error(response.status_code, body)
            error.retry_after = response.headers.get("Retry-After")
            raise error
        return _normalize(body, video_id, language)
    finally:
        if own_client:
            http.close()


class TranscriptAPICollector:
    name = "transcriptapi"
    capabilities = {Cap.TRANSCRIPTS}
    version = None

    def fetch(self, cap: Cap, target: Target, workdir: Path) -> FetchResult:
        if cap != Cap.TRANSCRIPTS or target.kind != TargetKind.VIDEO:
            raise Unsupported("TranscriptAPI does not support this request")
        token = secrets.get("TRANSCRIPTAPI_API_KEY")
        if not token:
            raise Blocked("TRANSCRIPTAPI_API_KEY is not set")
        transcript = fetch_transcript(target.id, "vi", token)
        return FetchResult(
            Normalized.model_validate({"schema": "h4wk.normalized/1", "transcripts": [transcript]})
        )

    def health_check(self) -> Health:
        return Health(
            bool(secrets.get("TRANSCRIPTAPI_API_KEY")),
            "Key configured" if secrets.get("TRANSCRIPTAPI_API_KEY") else "Key not configured",
        )


def from_config() -> TranscriptAPICollector:
    return TranscriptAPICollector()
