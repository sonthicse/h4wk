from datetime import date, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import inspect

from h4wk.alerts.query import AlertDashboard, dashboard_alerts
from h4wk.core.config import data_dir
from h4wk.core.db import get_engine
from h4wk.core.types import VN_TZ
from h4wk.evidence.catalog import RunCatalog

router = APIRouter(tags=["dashboard"])

ACTIVITY_DAYS = 14


class DayActivity(BaseModel):
    date: date
    captures: int
    analyzed: int


class FeaturedVideo(BaseModel):
    id: str
    title: str
    channel: str | None
    duration_s: float | None
    preview_url: str | None
    media_url: str | None = None
    media_height: int | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    finding_count: int


class Dashboard(BaseModel):
    channel_count: int
    video_count: int
    capture_count: int
    running_jobs: int
    featured_video: FeaturedVideo | None
    video_status: dict[str, int]
    coverage: dict[str, int]
    activity: list[DayActivity]


@router.get("/api/dashboard/alerts")
def alert_dashboard() -> AlertDashboard:
    return dashboard_alerts()


@router.get("/api/dashboard")
def dashboard() -> Dashboard:
    engine = get_engine()
    catalog = RunCatalog(engine, data_dir())
    now = datetime.now(VN_TZ)
    days = [now.date() - timedelta(days=i) for i in range(ACTIVITY_DAYS - 1, -1, -1)]
    first = days[0].strftime("%Y%m%d")
    with engine.connect() as conn:
        channel_count = (
            conn.exec_driver_sql(
                "SELECT count(*) FROM monitor_channels WHERE active=1"
            ).scalar_one()
            if inspect(conn).has_table("monitor_channels")
            else 0
        )
        video_count = conn.exec_driver_sql("SELECT count(*) FROM catalog_videos").scalar_one()
        running_jobs = conn.exec_driver_sql(
            "SELECT count(*) FROM jobs WHERE status='running'"
        ).scalar_one()
        video_status = {"with_alert": 0, "no_findings": 0, "incomplete": 0, "not_analyzed": 0}
        video_status.update(
            conn.exec_driver_sql("""
            SELECT CASE
                WHEN EXISTS (SELECT 1 FROM alert_findings_v2 f
                             WHERE f.video_id=v.id AND f.active=1) THEN 'with_alert'
                WHEN v.current_run_id IS NULL THEN 'not_analyzed'
                WHEN r.incomplete=1 THEN 'incomplete'
                ELSE 'no_findings' END AS state, count(*)
            FROM catalog_videos v LEFT JOIN catalog_runs r ON r.id=v.current_run_id GROUP BY state
        """).all()
        )
        coverage = dict(
            conn.exec_driver_sql("""
            SELECT count(json_extract(r.files, '$."timeline.json"')) AS timeline,
                   count(json_extract(r.files, '$."transcripts/stt.vi.json"')) AS speech_to_text,
                   count(json_extract(r.files, '$."ocr.json"')) AS ocr
            FROM catalog_videos v JOIN catalog_runs r ON r.id=v.current_run_id
        """)
            .mappings()
            .one()
        )
        featured_query = """
            WITH pending AS (
                SELECT f.video_id, max(CASE json_extract(f.data, '$.severity')
                    WHEN 'critical' THEN 4 WHEN 'high' THEN 3
                    WHEN 'medium' THEN 2 WHEN 'low' THEN 1 ELSE 0 END) AS rank
                FROM alert_findings_v2 f JOIN alerts_v2 a ON a.video_id=f.video_id
                WHERE a.status='pending' AND f.active=1 AND f.false_positive=0
                GROUP BY f.video_id
            )
            SELECT v.id, v.title, c.capture, c.path,
                (SELECT count(*) FROM alert_findings_v2 f
                 WHERE f.video_id=v.id AND f.active=1 AND f.false_positive=0) AS findings
            FROM catalog_videos v JOIN catalog_captures c ON c.video_id=v.id
            LEFT JOIN pending p ON p.video_id=v.id
            ORDER BY p.rank DESC, c.capture DESC, v.id
        """
        capture_count = conn.exec_driver_sql("SELECT count(*) FROM catalog_captures").scalar_one()
        capture_days = dict(
            conn.exec_driver_sql(
                "SELECT substr(capture, 1, 8), count(*) FROM catalog_captures "
                "WHERE capture >= ? GROUP BY substr(capture, 1, 8)",
                (first,),
            ).all()
        )
        analyzed_days = dict(
            conn.exec_driver_sql(
                "SELECT replace(substr(updated_at, 1, 10), '-', ''), count(*) FROM jobs "
                "WHERE status='done' AND step='analyze' AND run_id IS NOT NULL "
                "AND updated_at >= ? GROUP BY substr(updated_at, 1, 10)",
                (days[0].isoformat(),),
            ).all()
        )

    featured_video = None
    with engine.connect() as conn:
        for video_id, title, capture, path, findings in conn.exec_driver_sql(featured_query):
            try:
                data = catalog.read_capture(video_id, capture, verify_all=False)
            except (ValueError, OSError):
                continue
            root = (catalog.root / path).resolve()
            media = next(
                (
                    item
                    for item in data.media
                    if item.kind == "video"
                    and (root / item.file).resolve().is_relative_to(root)
                    and (root / item.file).is_file()
                ),
                None,
            )
            if featured_video is not None and media is None:
                continue
            base = f"/api/videos/{quote(video_id, safe='')}"
            image = next((item.file for item in data.thumbnails if item.file), None)
            featured_video = FeaturedVideo(
                id=video_id,
                title=title or video_id,
                channel=data.channel.title if data.channel else None,
                duration_s=data.video.duration_s if data.video else None,
                preview_url=f"{base}/captures/{capture}/files/{quote(image)}" if image else None,
                finding_count=findings,
                media_url=f"{base}/media?capture={capture}&original=true" if media else None,
                media_height=media.height if media else None,
                video_codec=media.vcodec if media else None,
                audio_codec=media.acodec if media else None,
            )
            if media:
                break

    return Dashboard(
        channel_count=channel_count,
        video_count=video_count,
        capture_count=capture_count,
        running_jobs=running_jobs,
        featured_video=featured_video,
        video_status=video_status,
        coverage=coverage,
        activity=[
            DayActivity(
                date=d, captures=capture_days.get(key, 0), analyzed=analyzed_days.get(key, 0)
            )
            for d in days
            for key in [d.strftime("%Y%m%d")]
        ],
    )
