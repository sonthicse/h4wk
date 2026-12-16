import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from h4wk.collectors.models import Normalized, Transcript
from h4wk.core.types import BBox, CaptureTs, Contract, NonNegFloat, RelPath
from h4wk.evidence.models import FileEntry, Manifest
from h4wk.evidence.writer import sha256_file
from h4wk.media import ocr, stt, transcripts
from h4wk.media.enrich import enrich
from h4wk.media.keyframes import Keyframe, extract_keyframes


class SpeechEvidence(Contract):
    id: str
    kind: Literal["speech"] = "speech"
    text: str
    start: NonNegFloat
    end: NonNegFloat

    @model_validator(mode="after")
    def _times(self) -> Self:
        if self.end < self.start:
            raise ValueError("end must be >= start")
        return self


class FrameEvidence(Contract):
    id: str
    kind: Literal["frame"] = "frame"
    frame: RelPath
    start: NonNegFloat | None
    scene: int | None = Field(default=None, ge=1)


class OcrEvidence(Contract):
    id: str
    kind: Literal["ocr"] = "ocr"
    frame: RelPath
    start: NonNegFloat | None
    text: str
    bbox: BBox
    score: float = Field(ge=0, le=1)


EvidenceItem = Annotated[SpeechEvidence | FrameEvidence | OcrEvidence, Field(discriminator="kind")]


class RunEvidence(Contract):
    schema_version: Literal["h4wk.media-evidence/1"]
    video_id: str
    capture: CaptureTs
    run_id: str
    items: list[EvidenceItem]

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        ids = [item.id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate evidence id")
        return self


def _evidence(
    data: Normalized,
    capture: str,
    run_id: str,
    out: Path,
    frames: list[Keyframe],
    lines: list[ocr.OcrLine],
) -> RunEvidence:
    assert data.video is not None
    sources = data.transcripts
    stt_path = out / "transcripts" / "stt.vi.json"
    if stt_path.is_file():
        sources = [Transcript.model_validate_json(stt_path.read_bytes()), *sources]
    chosen = transcripts.choose_transcript(sources, transcripts.TRANSCRIPT_PRIORITY)
    items: list[EvidenceItem] = []
    if chosen:
        items.extend(
            SpeechEvidence(
                id=f"speech:{chosen.kind.value}:{i:06d}", text=s.text, start=s.start, end=s.end
            )
            for i, s in enumerate(chosen.segments, 1)
        )
    items.extend(
        FrameEvidence(id=f"frame:{f.file}", frame=f.file, start=f.t, scene=f.scene) for f in frames
    )
    items.extend(
        FrameEvidence(id=f"thumbnail:{file}", frame=file, start=None)
        for file in dict.fromkeys(t.file for t in data.thumbnails if t.file)
    )
    counts: dict[tuple[str, str], int] = {}
    for line in lines:
        origin = "thumbnail" if line.t is None else "frame"
        key = (origin, line.frame)
        counts[key] = counts.get(key, 0) + 1
        items.append(
            OcrEvidence(
                id=f"ocr:{origin}:{line.frame}:{counts[key]:06d}",
                frame=line.frame,
                start=line.t,
                text=line.text,
                bbox=line.bbox,
                score=line.score,
            )
        )
    return RunEvidence(
        schema_version="h4wk.media-evidence/1",
        video_id=data.video.id,
        capture=capture,
        run_id=run_id,
        items=items,
    )


def process_capture(capture_dir: Path, run_id: str, *, worker: stt.SttWorker) -> Path:
    """Tạo sản phẩm riêng cho run; lỗi không công bố thư mục chưa hoàn tất."""
    if not re.fullmatch(r"r_[A-Za-z0-9_-]+", run_id):
        raise ValueError("invalid run id")
    data = Normalized.model_validate_json((capture_dir / "normalized.json").read_bytes())
    if data.video is None:
        raise ValueError("capture has no video")
    runs = capture_dir.parent.parent / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    target = runs / run_id
    if target.exists():
        raise FileExistsError(target)
    with TemporaryDirectory(prefix=".media-", dir=runs) as temp:
        out = Path(temp) / run_id
        out.mkdir()
        frames = []
        source_hash = None
        if any(item.kind == "video" for item in data.media):
            video_file = stt.transcribe_capture(capture_dir, out, worker)
            manifest = Manifest.model_validate_json((capture_dir / "manifest.json").read_bytes())
            source_hash = manifest.files[video_file].sha256
            frames = extract_keyframes(out)
        timeline = transcripts.read_capture_timeline(capture_dir, out)
        timeline.source_video_sha256 = source_hash
        lines = ocr.process_ocr(capture_dir, out)
        thumbnails = list(dict.fromkeys(t.file for t in data.thumbnails if t.file))
        enrich(timeline, out, frames, thumbnails, lines)
        evidence = _evidence(data, capture_dir.name, run_id, out, frames, lines)
        (out / "evidence.json").write_text(
            evidence.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8"
        )
        files = {
            str(path.relative_to(out)): FileEntry(
                sha256=sha256_file(path), bytes=path.stat().st_size
            ).model_dump()
            for path in out.rglob("*")
            if path.is_file()
        }
        (out / ".media-files.json").write_text(json.dumps(files, sort_keys=True), encoding="utf-8")
        out.rename(target)
    return target
