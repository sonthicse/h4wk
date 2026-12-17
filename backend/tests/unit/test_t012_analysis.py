import json

import httpx2
import pytest
from sqlalchemy import create_engine

from h4wk.alerts import service
from h4wk.analysis import context, runner
from h4wk.analysis.providers import Provider, ProviderFailure, Result
from h4wk.collectors.models import Comment, Normalized, Video
from h4wk.core.entities import Entity
from h4wk.media.run import FrameEvidence, OcrEvidence, RunEvidence, SpeechEvidence
from h4wk.media.timeline import Segment, Timeline


def inputs():
    run = RunEvidence(
        schema_version="h4wk.media-evidence/1",
        video_id="v",
        capture="20250101T000000",
        run_id="r_1",
        items=[
            SpeechEvidence(id="s1", text="Ông An phát biểu.", start=1, end=2),
            SpeechEvidence(id="s2", text="Một câu khác.", start=2, end=3),
            FrameEvidence(id="f1", frame="frames/a.jpg", start=4),
        ],
    )
    data = Normalized(
        schema="h4wk.normalized/1",
        video=Video(id="v", channel_id="c", title="Tin mới"),
        comments=[Comment(id="c1", text="Bình luận không tên")],
    )
    timeline = Timeline(
        schema="h4wk.timeline/1",
        video_id="v",
        capture=run.capture,
        segments=[Segment(id="seg_0001", start=0, end=5)],
    )
    return run, data, timeline


def answer(questions, positives=()):
    answers = {}
    for name, question in questions.items():
        if question["type"] == "noul":
            answers[name] = {"noul": int(name in positives)}
        else:
            options = list(question["criteria"])
            choice = next((x for x in ("violence", "high", "none") if x in options), options[0])
            answers[name] = {
                "choice": choice,
                "probabilities": {x: int(x == choice) for x in options},
            }
    return Result(
        {"answers": answers, "usage": {"tokens": 3}}, "fake", "test", [{"provider": "fake"}]
    )


def test_analysis_calls_use_sanitized_provider_usage(monkeypatch):
    run, data, timeline = inputs()

    def fake(p, s, q, **kw):
        return Result(
            {
                "answers": {name: {"noul": 0} for name in q},
                "usage": {
                    "input_tokens": 2,
                    "output_tokens": 0,
                    "secret": "fake-secret",
                    "url": "https://internal.invalid/secret",
                },
            },
            "fake",
            "test",
            [
                {
                    "provider": "fake",
                    "usage": {"input_tokens": 2, "output_tokens": 0},
                    "calls": [{"usage": {"input_tokens": 2, "output_tokens": 0}}],
                }
            ],
        )

    monkeypatch.setattr(runner.providers, "ask", fake)
    result = runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})
    assert result.calls[0]["usage"] == {"input_tokens": 2, "output_tokens": 0}
    assert "fake-secret" not in result.model_dump_json()
    assert "internal.invalid" not in result.model_dump_json()


def test_analysis_calls_usage_missing_is_null(monkeypatch):
    run, data, timeline = inputs()
    monkeypatch.setattr(
        runner.providers,
        "ask",
        lambda p, s, q, **kw: Result(
            {"answers": {name: {"noul": 0} for name in q}}, "fake", "test", [{}]
        ),
    )
    result = runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})
    assert result.calls[0]["usage"] is None


def test_negative_and_failure(monkeypatch):
    run, data, timeline = inputs()
    monkeypatch.setattr(runner.providers, "ask", lambda p, s, q, **kw: answer(q))
    result = runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})
    assert not result.findings and len(result.calls) == 3

    def fail(*args, **kwargs):
        raise ProviderFailure([{"provider": "fake", "error": "offline"}])

    monkeypatch.setattr(runner.providers, "ask", fail)
    with pytest.raises(ProviderFailure):
        runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})


def test_multiple_sources(monkeypatch):
    run, data, timeline = inputs()
    calls = []

    def fake(p, state, questions, **kwargs):
        calls.append((state, kwargs))
        if "suspect_0" in questions:
            return answer(questions, {k for k in questions if k.startswith("suspect_")})
        return answer(
            questions,
            {
                k
                for k, q in questions.items()
                if k.startswith("pair_") and "target none" in q["instructions"]
            }
            | {"related_0_1"},
        )

    monkeypatch.setattr(runner.providers, "ask", fake)
    result = runner.analyze_v2(
        run,
        data,
        timeline,
        [Entity(id="e_01", name="Ông An"), Entity(id="e_02", name="Không liên quan")],
        [],
        {"f1": b"jpeg"},
    )
    assert result.findings[0].evidence_ids == ["s1", "s2"]
    assert result.findings[0].evidence[0].quote == "Ông An phát biểu."
    assert any(f.evidence[0].start == 4 for f in result.findings)
    assert any(
        f.evidence[0].kind == "comment" and f.evidence[0].start is None for f in result.findings
    )
    assert calls[0][1]["images"] == [b"jpeg"]
    assert "Không liên quan" not in str(calls[0][0])
    assert result.run_id == run.run_id
    assert calls[0][0]["image_evidence_ids"] == ["f1"]
    assert len({f.input.category for f in result.findings if "s1" in f.evidence_ids}) > 1
    assert result.model_dump_json()
    with pytest.raises(ValueError):
        runner.analyze_v2(run, data, timeline, [], [], {"invalid": b"jpeg"})


def test_invalid_answer_through_real_ask(monkeypatch):
    run, data, timeline = inputs()
    real_ask = runner.providers.ask

    def fake_http(request):
        questions = json.loads(request.content)["questions"]
        reply = answer(questions).reply
        reply["answers"]["suspect_999"] = reply["answers"].pop("suspect_0")
        return httpx2.Response(200, json=reply)

    client = httpx2.Client(transport=httpx2.MockTransport(fake_http))
    monkeypatch.setattr(
        runner.providers,
        "ask",
        lambda p, s, q, **kw: real_ask(p, s, q, client=client, retries=0, **kw),
    )
    with pytest.raises(ProviderFailure):
        runner.analyze_v2(
            run,
            data,
            timeline,
            [],
            [Provider(provider="jev", model="test", secret="fake", images=True)],
            {"f1": b"jpeg"},
        )


def test_video_candidates_reach_comment_without_other_comment_entities(monkeypatch):
    run, data, timeline = inputs()
    data.comments.append(Comment(id="c2", text="Bà Bình"))
    seen = []

    def fake(p, state, questions, **kwargs):
        if any(item["id"] == "comment:c1" for item in state["evidence"]):
            seen.extend(candidate["id"] for candidate in state["candidates"])
        return answer(questions)

    monkeypatch.setattr(runner.providers, "ask", fake)
    runner.analyze_v2(
        run,
        data,
        timeline,
        [Entity(id="e_01", name="Ông An"), Entity(id="e_02", name="Bà Bình")],
        [],
        {"f1": b"jpeg"},
    )
    assert seen == ["e_01"]


def test_neighbour_evidence_is_not_analyzed_twice(monkeypatch):
    run, data, timeline = inputs()
    run.items = run.items[:2]
    timeline.segments = [
        Segment(id="seg_0001", start=0, end=2),
        Segment(id="seg_0002", start=2, end=4),
    ]
    seen = []

    def fake(p, state, questions, **kwargs):
        if any(name.startswith("suspect_") for name in questions):
            seen.extend(question["instructions"] for question in questions.values())
        return answer(questions)

    monkeypatch.setattr(runner.providers, "ask", fake)
    runner.analyze_v2(run, data, timeline, [], [], {})
    assert sum("evidence s1 " in text for text in seen) == 1
    assert sum("evidence s2 " in text for text in seen) == 1


def test_finding_identity_changes_with_evidence(monkeypatch):
    run, data, timeline = inputs()

    def fake(p, state, questions, **kwargs):
        if "suspect_0" in questions:
            return answer(questions, {"suspect_0"})
        return answer(questions, {"pair_0"})

    monkeypatch.setattr(runner.providers, "ask", fake)
    first = runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})
    second = runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})
    assert [f.input.key for f in first.findings] == [f.input.key for f in second.findings]
    run.items[0].text = "Nội dung đã đổi"
    changed = runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})
    assert first.findings[0].input.key != changed.findings[0].input.key


def test_comment_projection_and_replacement(monkeypatch, tmp_path):
    run, data, timeline = inputs()
    data.comments.append(Comment(id="c2", text="Bình luận khác"))

    def fake(p, state, questions, **kwargs):
        return answer(questions, {k for k in questions if k.startswith(("suspect_", "pair_"))})

    monkeypatch.setattr(runner.providers, "ask", fake)
    result = runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})
    comments = [f.input for f in result.findings if f.evidence[0].kind == "comment"]
    assert {f.source_id for f in comments} == {"c1", "c2"}
    assert all(f.source_kind == "comment" for f in comments)
    engine = create_engine(f"sqlite:///{tmp_path / 'alerts.db'}")
    service.ensure_schema(engine)
    with engine.begin() as conn:
        service.apply_in(conn, "v", comments, 0, complete=True)
        replacement = [f for f in comments if f.source_id == "c1"][:1]
        service.apply_comment(conn, "v", "c1", replacement, 1)
        result = service.apply_in(conn, "v", [], 2, complete=False)
        assert {f.finding.key for f in result.findings} == {
            f.key for f in comments if f.source_id == "c2"
        } | {replacement[0].key}


def test_frame_bytes_change_finding_identity(monkeypatch):
    run, data, timeline = inputs()

    def fake(p, state, questions, **kwargs):
        if any(k.startswith("suspect_") for k in questions):
            return answer(questions, {k for k in questions if k.startswith("suspect_")})
        return answer(questions, {k for k in questions if k.startswith("pair_")})

    monkeypatch.setattr(runner.providers, "ask", fake)

    def key(image):
        findings = runner.analyze_v2(run, data, timeline, [], [], {"f1": image}).findings
        return next(f.input.key for f in findings if f.evidence_ids == ["f1"])

    assert key(b"jpeg-one") == key(b"jpeg-one")
    assert key(b"jpeg-one") != key(b"jpeg-two")


def test_ocr_and_thumbnail_image_identity(monkeypatch):
    run, data, timeline = inputs()
    run.items = [
        FrameEvidence(id="thumb", frame="thumb.jpg", start=None),
        OcrEvidence(
            id="ocr", frame="thumb.jpg", start=None, text="text", bbox=(0, 0, 1, 1), score=0.9
        ),
    ]

    def fake(p, state, questions, **kwargs):
        return answer(questions, {k for k in questions if k.startswith(("suspect_", "pair_"))})

    monkeypatch.setattr(runner.providers, "ask", fake)

    def keys(images):
        findings = runner.analyze_v2(run, data, timeline, [], [], images).findings
        return {
            tuple(f.evidence_ids): f.input.key
            for f in findings
            if f.evidence_ids in (["ocr"], ["thumb"])
        }

    first = keys({"thumb": b"one"})
    assert set(first) == {("ocr",), ("thumb",)}
    assert first == keys({"thumb": b"one"})
    second = keys({"thumb": b"two"})
    assert all(first[k] != second[k] for k in first)


def test_missing_frame_fails_before_provider(monkeypatch):
    run, data, timeline = inputs()
    called = []
    monkeypatch.setattr(runner.providers, "ask", lambda *a, **kw: called.append(True))
    with pytest.raises(ValueError, match="Missing image"):
        runner.analyze_v2(run, data, timeline, [], [], {})
    assert not called
    run.items.append(
        OcrEvidence(id="ocr", frame="other.jpg", start=4, text="x", bbox=(0, 0, 1, 1), score=0.9)
    )
    with pytest.raises(ValueError, match="Missing image.*ocr"):
        runner.analyze_v2(run, data, timeline, [], [], {"f1": b"jpeg"})
    assert not called
    with pytest.raises(ValueError, match="Unknown frame"):
        runner.analyze_v2(run, data, timeline, [], [], {"bad": b"jpeg"})
    assert not called


def test_later_ocr_batch_attaches_frame(monkeypatch):
    run, data, timeline = inputs()
    run.items = [FrameEvidence(id="frame", frame="f.jpg", start=2)] + [
        OcrEvidence(id=f"ocr{i:02}", frame="f.jpg", start=2, text="x", bbox=(0, 0, 1, 1), score=0.9)
        for i in range(12)
    ]
    seen = []

    def fake(p, state, questions, **kwargs):
        if any(item["id"] == "ocr11" for item in state["evidence"]):
            seen.append((state["image_evidence_ids"], kwargs["images"], questions))
        return answer(questions)

    monkeypatch.setattr(runner.providers, "ask", fake)
    runner.analyze_v2(run, data, timeline, [], [], {"frame": b"jpeg"})
    assert seen and all(ids == ["frame"] and images == [b"jpeg"] for ids, images, _ in seen)
    assert all("evidence frame " not in str(questions) for _, _, questions in seen)


def test_same_path_distinguishes_thumbnail(monkeypatch):
    run, data, timeline = inputs()
    run.items = [
        FrameEvidence(id="frame", frame="same.jpg", start=2),
        FrameEvidence(id="thumb", frame="same.jpg", start=None),
        OcrEvidence(
            id="ocr-frame", frame="same.jpg", start=2, text="x", bbox=(0, 0, 1, 1), score=0.9
        ),
        OcrEvidence(
            id="ocr-thumb", frame="same.jpg", start=None, text="x", bbox=(0, 0, 1, 1), score=0.9
        ),
    ]
    seen = {}

    def fake(p, state, questions, **kwargs):
        for item in state["evidence"]:
            if item["id"].startswith("ocr-"):
                seen[item["id"]] = (state["image_evidence_ids"], kwargs["images"])
        return answer(questions)

    monkeypatch.setattr(runner.providers, "ask", fake)
    runner.analyze_v2(run, data, timeline, [], [], {"frame": b"video", "thumb": b"thumbnail"})
    assert seen == {"ocr-frame": (["frame"], [b"video"]), "ocr-thumb": (["thumb"], [b"thumbnail"])}


def test_producer_order_grouped_by_time():
    run, _, timeline = inputs()
    run.items = [SpeechEvidence(id=f"s{i}", text="x", start=i, end=i + 0.5) for i in range(8)]
    run.items += [
        FrameEvidence(id="frame", frame="f.jpg", start=2),
        OcrEvidence(id="ocr", frame="f.jpg", start=2, text="x", bbox=(0, 0, 1, 1), score=0.9),
    ]
    timeline.segments = [Segment(id="seg_0001", start=0, end=10)]
    batches = list(context.groups([item.model_dump(mode="json") for item in run.items], timeline))
    assert any({"s2", "frame", "ocr"} <= {item["id"] for item in batch} for batch, _ in batches)
    assert sum(len(primary) for _, primary in batches) == len(run.items)
    assert len(set.union(*(primary for _, primary in batches))) == len(run.items)


def test_same_segment_batch_neighbours():
    run, _, timeline = inputs()
    run.items = [SpeechEvidence(id=f"s{i}", text="x", start=i, end=i + 0.5) for i in range(8)]
    timeline.segments = [Segment(id="seg_0001", start=0, end=10)]
    groups = list(context.groups([i.model_dump(mode="json") for i in run.items], timeline))
    assert "s6" in [item["id"] for item in groups[0][0]]
    assert "s5" in [item["id"] for item in groups[1][0]]
    assert set.union(*(primary for _, primary in groups)) == {f"s{i}" for i in range(8)}
    assert sum(len(primary) for _, primary in groups) == 8


def test_bounded_question_growth(monkeypatch):
    run, data, timeline = inputs()
    counts = []

    def fake(p, state, questions, **kwargs):
        counts.append(len(questions))
        return answer(questions, {k for k in questions if k.startswith("suspect_")})

    monkeypatch.setattr(runner.providers, "ask", fake)
    for n in (10, 20):
        run.items = [
            SpeechEvidence(id=f"s{i}", text="Lời nói", start=i * 10, end=i * 10 + 1)
            for i in range(n)
        ]
        timeline.segments = [
            Segment(id=f"seg_{i:04d}", start=i * 10, end=i * 10 + 5) for i in range(n)
        ]
        counts.clear()
        runner.analyze_v2(run, data, timeline, [], [], {})
        if n == 10:
            first = sum(counts)
        else:
            assert sum(counts) < first * 2.1
