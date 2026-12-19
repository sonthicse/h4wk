import hashlib
import json
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from h4wk.alerts.service import FindingInput
from h4wk.analysis import context, evidence, jev, providers
from h4wk.analysis.models import (
    AnalysisEvidence,
    AnalysisFinding,
    AnalysisResult,
    Confidence,
    EntityHit,
    Finding,
    Occurrence,
    Severity,
    SourceKind,
    Trigger,
)
from h4wk.analysis.normalize import matches_name, normalize
from h4wk.analysis.static import LexiconEntry, find_insult, load_lexicon
from h4wk.collectors.models import Normalized
from h4wk.core.entities import Entity
from h4wk.core.ids import new_ulid
from h4wk.media.timeline import Timeline


def analyze_v2(run, data, timeline, entities, provider_list, images, matches=None):
    """Phân tích bằng chứng của run; lỗi provider được truyền cho caller."""
    matches = matches or {}
    items = evidence.collect(run, data, images, matches)
    if timeline.video_id != run.video_id or timeline.capture != run.capture:
        raise ValueError("Timeline does not match run")
    known = {entity.id for entity in entities}
    if any(set(ids) - known for ids in matches.values()):
        raise ValueError("Unknown matched entity")
    frame_hashes, frame_ids = {}, {}
    for item in items:
        if item["id"] in images:
            key = (item["frame"], item["start"] is None)
            digest = hashlib.sha256(images[item["id"]]).hexdigest()
            if key in frame_hashes and frame_hashes[key] != digest:
                raise ValueError("Conflicting frame image bytes")
            frame_hashes[key] = digest
            frame_ids[key] = item["id"]
    video_items = [item for item in items if item["kind"] != "comment"]
    video_candidates = context.candidates(video_items, entities, matches)
    findings, calls = {}, []
    for batch, primary in context.groups(items, timeline):
        local_matches = {item["id"]: matches[item["id"]] for item in batch if item["id"] in matches}
        part = _analyze_context(
            run,
            batch,
            entities,
            provider_list,
            images,
            local_matches,
            video_candidates,
            primary,
            frame_hashes,
            frame_ids,
        )
        findings.update({finding.input.key: finding for finding in part.findings})
        calls.extend(part.calls)
    return AnalysisResult(
        run_id=run.run_id, findings=list(findings.values()), calls=calls, question_version="t012/1"
    )


def analyze_comment_delta(run, comment, parent, entities, provider_list, video_candidates):
    """Phân tích một bình luận với ngữ cảnh cha đã được caller đối chiếu video."""
    if parent is not None and parent.id != comment.parent_id:
        raise ValueError("Parent does not match comment")
    items = [
        {
            "id": f"comment:{item.id}",
            "kind": "comment",
            "text": item.text,
            "parent_id": item.parent_id,
        }
        for item in (comment, parent)
        if item is not None
    ]
    return _analyze_context(
        run, items, entities, provider_list, {}, {}, video_candidates, {items[0]["id"]}, {}, {}
    )


def _analyze_context(
    run,
    items,
    entities,
    provider_list,
    images,
    matches,
    video_candidates,
    primary,
    frame_hashes,
    frame_ids,
):
    candidates = list(
        {
            candidate["id"]: candidate
            for candidate in [*video_candidates, *context.candidates(items, entities, matches)]
        }.values()
    )
    image_ids = list(
        dict.fromkeys(
            frame_ids[(item["frame"], item.get("start") is None)]
            for item in items
            if item.get("frame")
        )
    )
    state = {
        "evidence": items,
        "candidates": candidates,
        "matches": matches,
        "image_evidence_ids": image_ids,
    }
    image_bytes = [images[image_id] for image_id in image_ids]
    questions = {
        f"suspect_{i}": {"type": "noul", "instructions": f"Is evidence {item['id']} suspicious?"}
        for i, item in enumerate(items)
        if item["id"] in primary
    }
    first = providers.ask(provider_list, state, questions, images=image_bytes)
    calls = [
        {
            "provider": first.provider,
            "model": first.model,
            "usage": first.attempts[-1].get("usage") if first.attempts else None,
            "attempts": first.attempts,
        }
    ]
    suspects = [
        i
        for i, item in enumerate(items)
        if item["id"] in primary and first.reply["answers"][f"suspect_{i}"]["noul"] >= 0.5
    ]
    if not suspects:
        return AnalysisResult(
            run_id=run.run_id, findings=[], calls=calls, question_version="t012/1"
        )
    categories = (
        "insult",
        "unsupported_accusation",
        "fabrication",
        "incitement",
        "violence",
        "hate",
        "state_secret",
        "forgery",
    )
    pairs = [
        (i, category, target)
        for i in suspects
        for category in categories
        for target in [None, *(candidate["id"] for candidate in candidates)]
    ]
    findings = {}
    # ponytail: Mỗi lô tối đa 16 cặp; đổi khi benchmark giới hạn provider.
    for offset in range(0, len(pairs), 16):
        questions = {}
        batch = pairs[offset : offset + 16]
        for k, (i, category, target) in enumerate(batch):
            label = f"evidence {items[i]['id']}, category {category}, target {target or 'none'}"
            questions[f"pair_{k}"] = {
                "type": "noul",
                "instructions": f"Does {label} describe a violation?",
            }
            questions[f"severity_{k}"] = {
                "type": "choice",
                "instructions": f"Choose severity for {label}.",
                "criteria": {x: x for x in ("low", "medium", "high", "critical")},
            }
            for j, item in enumerate(items):
                if i != j:
                    questions[f"related_{k}_{j}"] = {
                        "type": "noul",
                        "instructions": (
                            f"Does evidence {item['id']} support the violation in {label}?"
                        ),
                    }
        try:
            second = providers.ask(provider_list, state, questions, images=image_bytes)
        except providers.ProviderFailure as exc:
            exc.completed_calls = calls
            raise
        calls.append(
            {
                "provider": second.provider,
                "model": second.model,
                "usage": second.attempts[-1].get("usage") if second.attempts else None,
                "attempts": second.attempts,
            }
        )
        answers = second.reply["answers"]
        for k, (i, category, target) in enumerate(batch):
            if answers[f"pair_{k}"]["noul"] < 0.5:
                continue
            selected = [
                item
                for j, item in enumerate(items)
                if j == i or answers[f"related_{k}_{j}"]["noul"] >= 0.5
            ]
            selected.sort(key=lambda item: item["id"])
            refs = [
                AnalysisEvidence(
                    id=item["id"],
                    kind=item["kind"],
                    quote=item.get("text"),
                    start=item.get("start"),
                    end=item.get("end"),
                    frame=item.get("frame"),
                )
                for item in selected
            ]
            identity = [
                {
                    **ref.model_dump(mode="json"),
                    "image_sha256": frame_hashes.get((ref.frame, ref.start is None)),
                }
                for ref in refs
            ]
            digest = hashlib.sha256(
                json.dumps(identity, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            projection = FindingInput(
                source_kind="comment" if items[i]["kind"] == "comment" else "evidence",
                source_id=items[i]["id"].removeprefix("comment:")
                if items[i]["kind"] == "comment"
                else run.video_id,
                location=digest,
                content=digest,
                entity=target,
                category=category,
                severity=answers[f"severity_{k}"]["choice"],
            )
            findings[projection.key] = AnalysisFinding(
                evidence_ids=[ref.id for ref in refs], evidence=refs, input=projection
            )
    return AnalysisResult(
        run_id=run.run_id, findings=list(findings.values()), calls=calls, question_version="t012/1"
    )


def analyze(
    data: Normalized,
    timeline: Timeline,
    entities: list[Entity],
    lexicon: list[LexiconEntry] | None,
    run_id: str,
    output_dir: Path,
    extra_hits: list[EntityHit] | None = None,
    use_jev: bool = False,
    derived_dir: Path | None = None,
    capture_dir: Path | None = None,
) -> tuple[list[EntityHit], list[Finding], str | None]:
    if lexicon is None:
        lexicon = load_lexicon()
    hits: list[EntityHit] = []
    findings: list[Finding] = []

    def scan(text, via, segment=None, comment_id=None, frame=None, bbox=None):
        for entity in entities:
            if not matches_name(text, [entity.name, *entity.aliases], entity.abbreviations):
                continue
            hit = EntityHit(
                entity=entity.id,
                via=via,
                segment_id=segment.id if segment else None,
                comment_id=comment_id,
                frame=frame,
                bbox=bbox,
            )
            hits.append(hit)
            entry = find_insult(text, lexicon)
            if entry is not None:
                findings.append(
                    Finding(
                        id=f"f_{new_ulid()}",
                        run_id=run_id,
                        video_id=timeline.video_id,
                        capture=timeline.capture,
                        analyzer="static",
                        analyzer_version="0.1.0",
                        source_kind=via,
                        triggers=[Trigger(**hit.model_dump(exclude={"entity"}))],
                        segment_id=hit.segment_id,
                        comment_id=comment_id,
                        start=segment.start if segment else None,
                        end=segment.end if segment else None,
                        quote=text,
                        frame=frame,
                        bbox=bbox,
                        entity=entity.id,
                        category=entry.category,
                        severity="medium",
                        confidence="unverified",
                        reason=f"Từ điển nhóm '{entry.group}': '{entry.phrase}'.",
                    )
                )

    if data.video:
        scan(data.video.title, "title")
        scan(data.video.description, "description")
    for segment in timeline.segments:
        scan(segment.speech, "speech", segment)
        for item in segment.ocr:
            scan(item.text, "ocr", segment, frame=item.frame, bbox=item.bbox)
    for thumbnail in timeline.thumbnails:
        for item in thumbnail.ocr:
            scan(item.text, "thumbnail", frame=thumbnail.file, bbox=item.bbox)
    for comment in data.comments:
        scan(comment.text, "comment", comment_id=comment.id)

    hits.extend(extra_hits or [])

    errors: list[str] = []
    records: list[dict] | None = None

    def merge(part_findings, part_records):
        nonlocal findings, records
        records = (records or []) + part_records

        def slot(f):
            return _slot(f), f.source_kind == SourceKind.SPEECH

        replaced = {slot(f) for f in part_findings}
        findings = [f for f in findings if f.analyzer != "static" or slot(f) not in replaced]
        findings.extend(part_findings)

    if use_jev:
        part_findings, part_records, error = jev.classify(
            data,
            timeline,
            entities,
            hits,
            run_id,
            derived_dir=derived_dir,
            capture_dir=capture_dir,
        )
        merge(part_findings, part_records)
        if error:
            errors.append(error)
    jev_error = "; ".join(errors) or None
    references = [data.video.title, data.video.description] if data.video else []
    references += [segment.speech for segment in timeline.segments]
    findings = group_repeats(findings, references)

    output_dir.mkdir(parents=True, exist_ok=True)
    for filename, items in (("hits.json", hits), ("findings.json", findings)):
        content = [item.model_dump(mode="json", by_alias=True) for item in items]
        _write(output_dir / filename, content)
    if records is not None:
        _write(output_dir / "jev.json", records)
    return hits, findings, jev_error


def _slot(finding: Finding) -> tuple[str, str]:
    if finding.comment_id:
        place = finding.comment_id
    elif finding.segment_id:
        place = finding.segment_id
    elif finding.source_kind == "thumbnail" and finding.frame:
        place = finding.frame
    else:
        place = finding.source_kind.value
    return place, finding.entity


def _write(path: Path, content: list) -> None:
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def slots(finding: Finding) -> list[tuple[str, str]]:
    if finding.occurrences:
        return [(o.segment_id, finding.entity) for o in finding.occurrences]
    return [_slot(finding)]


REPEAT_KINDS = {SourceKind.OCR}
SAME_QUOTE_RATIO = 0.8
_SEVERITY = list(Severity)
_CONFIDENCE = list(Confidence)


def _fold(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", normalize(text)).split())


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def group_repeats(findings: list[Finding], references: list[str] = ()) -> list[Finding]:
    groups: list[tuple[list[str], list[Finding]]] = []
    for finding in findings:
        if (
            finding.source_kind not in REPEAT_KINDS
            or finding.start is None
            or finding.analyzer == "jev"
        ):
            continue
        text = _fold(finding.quote)
        for texts, members in groups:
            head = members[0]
            same = (head.analyzer, head.entity, head.category) == (
                finding.analyzer,
                finding.entity,
                finding.category,
            )
            if same and any(_ratio(seen, text) >= SAME_QUOTE_RATIO for seen in texts):
                members.append(finding)
                if text not in texts:
                    texts.append(text)
                break
        else:
            groups.append(([text], [finding]))
    merged = {id(members[0]): _merge(members, references) for _, members in groups}
    grouped = {id(f) for _, members in groups for f in members}
    return [merged.get(id(f), f) for f in findings if id(f) in merged or id(f) not in grouped]


def _reading(quotes: list[str], references: list[str]) -> str:
    length = Counter(len(q) for q in quotes).most_common(1)[0][0]
    same = [q for q in quotes if len(q) == length]
    voted = "".join(Counter(chars).most_common(1)[0][0] for chars in zip(*same, strict=True))
    target = _fold(voted)
    size = len(target.split())
    best, best_ratio = voted, 0.9
    for text in references:
        words = text.split()
        for n in (size - 1, size, size + 1):
            for i in range(max(0, len(words) - n + 1)):
                candidate = " ".join(words[i : i + n]).strip(",.;:!?\"'“”()")
                ratio = _ratio(_fold(candidate), target)
                if ratio > best_ratio:
                    best, best_ratio = candidate, ratio
    return best


def _merge(members: list[Finding], references: list[str]) -> Finding:
    if len(members) == 1:
        return members[0]
    members = sorted(members, key=lambda f: f.start or 0.0)
    head = members[0]
    occurrences: dict[str, Occurrence] = {}
    for f in members:
        start, place = f.start or 0.0, str(f.segment_id)
        occurrences.setdefault(
            place, Occurrence(segment_id=place, start=start, end=f.end or start, frame=f.frame)
        )
    triggers = list({t.model_dump_json(): t for f in members for t in f.triggers}.values())
    places = sorted(occurrences.values(), key=lambda o: o.start)
    reason = head.reason
    if len(places) > 1:
        reason += f" Xuất hiện ở {len(places)} đoạn."
    return Finding.model_validate(
        {
            **head.model_dump(),
            "quote": _reading([f.quote for f in members], references),
            "triggers": [t.model_dump() for t in triggers],
            "severity": max((f.severity for f in members), key=_SEVERITY.index),
            "confidence": max((f.confidence for f in members), key=_CONFIDENCE.index),
            "reason": reason,
            "occurrences": [o.model_dump() for o in places] if len(places) > 1 else [],
        }
    )
