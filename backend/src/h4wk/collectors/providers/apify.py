import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx2
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field, Session, SQLModel

from h4wk.collectors.base import Blocked, FetchResult, Health, QuotaExceeded, Transient, Unsupported
from h4wk.collectors.models import Cap, Channel, Comment, Normalized, Video
from h4wk.collectors.targets import Target, TargetKind
from h4wk.core import secrets
from h4wk.core.db import get_engine

API = "https://api.apify.com/v2"
ACTORS = {"videos": "streamers~youtube-scraper", "comments": "streamers~youtube-comments-scraper"}
Kind = Literal["videos", "comments"]
_ID = re.compile(r"[A-Za-z0-9_-]+")


class AmbiguousStart(Blocked):
    """Không được tự khởi tạo lại khi không biết Actor đã chạy hay chưa."""


@dataclass
class ApifyResult:
    run_id: str
    complete: bool = False
    videos: list[Video] = field(default_factory=list)
    channels: list[Channel] = field(default_factory=list)
    comments: list[Comment] = field(default_factory=list)
    errors: int = 0


class Apify:
    def __init__(self, token: str, *, client: httpx2.Client | None = None, page_size: int = 1000):
        if not isinstance(token, str) or not token or any(not 33 <= ord(c) <= 126 for c in token):
            raise Blocked("Invalid Apify token")
        if not isinstance(page_size, int) or isinstance(page_size, bool) or page_size < 1:
            raise Blocked("Invalid page size")
        self.token = token
        self.client = client or httpx2.Client()
        self.page_size = page_size

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx2.Response:
        try:
            response = self.client.request(
                method,
                API + path,
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=30,
                follow_redirects=False,
                **kwargs,
            )
        except httpx2.HTTPError:
            if method == "POST":
                raise AmbiguousStart("Apify start outcome unknown") from None
            raise Transient("Apify transport error") from None
        if response.status_code in {402, 429}:
            error = QuotaExceeded("Apify quota or rate limit exceeded")
            error.retry_after = response.headers.get("Retry-After")
            raise error
        if response.status_code in {408, 425} or response.status_code >= 500:
            if method == "POST":
                raise AmbiguousStart("Apify start outcome unknown")
            error = Transient("Apify temporarily unavailable")
            error.retry_after = response.headers.get("Retry-After")
            raise error
        if not 200 <= response.status_code < 300:
            raise Blocked(f"Apify request failed ({response.status_code})")
        return response

    def start(self, kind: Kind, url: str, *, limit: int = 1000) -> str:
        if kind not in ACTORS or not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise Blocked("Invalid Apify request")
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except (ValueError, TypeError):
            raise Blocked("Invalid YouTube URL") from None
        if (
            parsed.scheme != "https"
            or parsed.hostname not in {"youtube.com", "www.youtube.com", "youtu.be"}
            or parsed.username
            or parsed.password
            or port not in (None, 443)
        ):
            raise Blocked("Invalid YouTube URL")
        payload = {
            "startUrls": [{"url": url}],
            "maxComments" if kind == "comments" else "maxResults": limit,
        }
        response = self._request("POST", f"/acts/{ACTORS[kind]}/runs", json=payload)
        try:
            run_id = response.json()["data"]["id"]
            if not isinstance(run_id, str) or not _ID.fullmatch(run_id):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise AmbiguousStart("Apify start outcome unknown") from None
        return run_id

    def read(self, kind: Kind, run_id: str, *, limit: int) -> ApifyResult:
        """Caller phải truyền lại giới hạn đã dùng khi khởi tạo run."""
        if (
            kind not in ACTORS
            or not isinstance(run_id, str)
            or not _ID.fullmatch(run_id)
            or not isinstance(limit, int)
            or isinstance(limit, bool)
            or limit < 1
        ):
            raise Blocked("Invalid Apify run")
        response = self._request("GET", f"/actor-runs/{run_id}")
        try:
            data = response.json()["data"]
            status = data["status"]
        except (ValueError, KeyError, TypeError):
            raise Transient("Apify returned invalid run") from None
        if not isinstance(status, str):
            raise Transient("Apify returned invalid run")
        if status in {"READY", "RUNNING"}:
            raise Transient("Apify run is not finished")
        if status != "SUCCEEDED":
            raise Blocked("Apify run failed")
        dataset = data.get("defaultDatasetId")
        if not isinstance(dataset, str) or not _ID.fullmatch(dataset):
            raise Transient("Apify returned invalid dataset")
        result = ApifyResult(run_id=run_id)
        offset = 0
        total = None
        while True:
            response = self._request(
                "GET",
                f"/datasets/{dataset}/items",
                params={"offset": offset, "limit": self.page_size, "clean": "true"},
            )
            try:
                rows = response.json()
                page_total = int(response.headers["x-apify-pagination-total"])
                page_offset = int(response.headers["x-apify-pagination-offset"])
                count = int(response.headers["x-apify-pagination-count"])
                if (
                    not isinstance(rows, list)
                    or page_total < 0
                    or page_offset != offset
                    or count != len(rows)
                    or count > self.page_size
                    or offset + count > page_total
                    or (total is not None and total != page_total)
                ):
                    return result
            except (ValueError, KeyError, TypeError):
                return result
            total = page_total
            for row in rows:
                try:
                    if not isinstance(row, dict) or "error" in row:
                        raise ValueError
                    if kind == "comments":
                        result.comments.append(
                            Comment(
                                id=row["cid"],
                                parent_id=row.get("replyToCid"),
                                text=row["comment"],
                                like_count=row.get("voteCount"),
                            )
                        )
                    else:
                        result.videos.append(
                            Video(
                                id=row["id"],
                                channel_id=row["channelId"],
                                title=row.get("title") or "",
                                view_count=row.get("viewCount"),
                                like_count=row.get("likes"),
                                comment_count=row.get("commentsCount"),
                                published_at=row.get("date"),
                            )
                        )
                        if row.get("numberOfSubscribers") is not None:
                            result.channels.append(
                                Channel(
                                    id=row["channelId"],
                                    title=row.get("channelName") or "",
                                    subscriber_count=row["numberOfSubscribers"],
                                )
                            )
                except (ValueError, KeyError, TypeError, ValidationError):
                    result.errors += 1
            offset += count
            if offset == total:
                result.complete = result.errors == 0 and total < limit
                return result
            if not count:
                return result


class ApifyRunRow(SQLModel, table=True):
    __tablename__ = "apify_runs"
    collection_id: str = Field(primary_key=True)
    kind: str = Field(primary_key=True)
    target: str = Field(primary_key=True)
    limit: int
    run_id: str | None = None


class ApifyCollector:
    name = "apify"
    capabilities = {Cap.VIDEO_METADATA, Cap.CHANNEL_VIDEOS, Cap.PLAYLIST_VIDEOS, Cap.COMMENTS}
    version = None

    def __init__(self, limit: int = 1000) -> None:
        self.limit = limit

    def health_check(self) -> Health:
        return Health(
            bool(secrets.get("APIFY_API_TOKEN")),
            "Key configured" if secrets.get("APIFY_API_TOKEN") else "Key not configured",
        )

    def fetch(self, cap: Cap, target: Target, workdir: Path) -> FetchResult:
        raise Unsupported("Apify requires a durable collection ID")

    def fetch_for_collection(
        self, cap: Cap, target: Target, workdir: Path, collection_id: str
    ) -> FetchResult:
        if cap == Cap.COMMENTS and target.kind == TargetKind.VIDEO:
            kind: Kind = "comments"
        elif cap == Cap.VIDEO_METADATA and target.kind == TargetKind.VIDEO:
            kind = "videos"
        elif cap == Cap.CHANNEL_VIDEOS and target.kind == TargetKind.CHANNEL:
            kind = "videos"
        elif cap == Cap.PLAYLIST_VIDEOS and target.kind == TargetKind.PLAYLIST:
            kind = "videos"
        else:
            raise Unsupported("Apify does not support this request")
        token = secrets.get("APIFY_API_TOKEN")
        if not token:
            raise Blocked("APIFY_API_TOKEN is not set")
        engine = get_engine()
        ApifyRunRow.__table__.create(engine, checkfirst=True)
        key = (collection_id, kind, target.url)
        with Session(engine) as session:
            row = session.get(ApifyRunRow, key)
            if row is None:
                row = ApifyRunRow(
                    collection_id=collection_id, kind=kind, target=target.url, limit=self.limit
                )
                session.add(row)
                try:
                    session.commit()
                except IntegrityError:
                    session.rollback()
                    raise Blocked("Apify start already reserved") from None
                api = Apify(token)
                run_id = api.start(kind, target.url, limit=row.limit)
                row.run_id = run_id
                session.add(row)
                session.commit()
            else:
                api = Apify(token)
            if not row.run_id:
                raise AmbiguousStart("Apify start outcome unknown")
            result = api.read(kind, row.run_id, limit=row.limit)
        if not result.complete:
            raise Transient("Apify dataset incomplete")
        data: dict[str, Any] = {"schema": "h4wk.normalized/1"}
        if cap == Cap.COMMENTS:
            data["comments"] = result.comments
        elif cap == Cap.VIDEO_METADATA:
            video = next((v for v in result.videos if v.id == target.id), None)
            if video is None:
                raise Transient("Apify video metadata missing")
            data["video"] = video
            data["channel"] = next((c for c in result.channels if c.id == video.channel_id), None)
        else:
            data["video_ids"] = [v.id for v in result.videos]
        return FetchResult(Normalized.model_validate(data))


def from_config() -> ApifyCollector:
    return ApifyCollector()
