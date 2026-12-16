"""Nguồn theo capability cho một lượt lịch có định danh bền do caller cấp."""

import hashlib
import tempfile
from pathlib import Path

from h4wk.collectors.models import Cap
from h4wk.collectors.orchestrator import _TempWorkdirs
from h4wk.collectors.targets import Target, TargetKind
from h4wk.monitor.comments import CommentPage


class MonitorSources:
    def __init__(self, orchestrator, collection_id):
        if not isinstance(collection_id, str) or not collection_id.strip():
            raise ValueError("A durable collection ID is required")
        self.orchestrator = orchestrator
        self.collection_id = collection_id
        self.calls = []

    def _collect(self, cap, kind, identifier):
        target = Target(kind, identifier)
        digest = hashlib.sha256(
            f"{len(self.collection_id)}:{self.collection_id}:{cap}:{kind}:{identifier}".encode()
        ).hexdigest()
        complete = []
        with tempfile.TemporaryDirectory() as tmp:
            provider, part = self.orchestrator._collect_cap(
                cap, target, _TempWorkdirs(Path(tmp)), self.calls, digest, complete
            )
        if provider is None or part is None:
            raise RuntimeError(f"No source returned {cap}")
        return provider, part, bool(complete and complete[0])

    def list_videos(self, channel_id):
        _, part, _ = self._collect(Cap.CHANNEL_VIDEOS, TargetKind.CHANNEL, channel_id)
        return list(dict.fromkeys(part.video_ids))

    def channel_statistics(self, channel_id):
        provider, part, _ = self._collect(Cap.CHANNEL_METADATA, TargetKind.CHANNEL, channel_id)
        if part.channel is None:
            raise RuntimeError("Channel metadata missing")
        return part.channel, provider

    def metadata(self, video_id):
        provider, part, _ = self._collect(Cap.VIDEO_METADATA, TargetKind.VIDEO, video_id)
        if part.video is None:
            raise RuntimeError("Video metadata missing")
        return part.video, provider

    def video_statistics(self, video_id):
        return self.metadata(video_id)

    def comments(self, video_id):
        provider, part, complete = self._collect(Cap.COMMENTS, TargetKind.VIDEO, video_id)
        return [CommentPage(video_id, provider, "all", complete, part.comments)]
