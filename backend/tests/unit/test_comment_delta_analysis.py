import pytest

from h4wk.analysis import runner
from h4wk.analysis.providers import ProviderFailure, Result
from h4wk.collectors.models import Comment, Normalized, Video
from h4wk.core.entities import Entity
from h4wk.media.run import RunEvidence
from h4wk.media.timeline import Timeline


def test_delta_matches_full_and_parent_is_context(monkeypatch):
    run = RunEvidence(
        schema_version="h4wk.media-evidence/1",
        video_id="v",
        capture="20250101T000000",
        run_id="r_1",
        items=[],
    )
    parent = Comment(id="p", text="Ông An")
    child = Comment(id="c", parent_id="p", text="Bình luận")
    entities = [Entity(id="e_01", name="Ông An")]
    data = Normalized(
        schema="h4wk.normalized/1",
        video=Video(id="v", channel_id="c", title=""),
        comments=[parent, child],
    )
    timeline = Timeline(schema="h4wk.timeline/1", video_id="v", capture=run.capture, segments=[])
    calls = []

    def fake(providers, state, questions, **kwargs):
        calls.append((state, questions))
        answers = {}
        for name, question in questions.items():
            if question["type"] == "noul":
                answers[name] = {"noul": int(name.startswith(("suspect_", "pair_", "related_")))}
            else:
                choices = question["criteria"]
                answers[name] = {
                    "choice": "high",
                    "probabilities": {x: int(x == "high") for x in choices},
                }
        return Result({"answers": answers}, "fake", "test", [])

    monkeypatch.setattr(runner.providers, "ask", fake)
    full = runner.analyze_v2(run, data, timeline, entities, [], {})
    calls.clear()
    delta = runner.analyze_comment_delta(run, child, parent, entities, [], [])
    assert {f.input.key for f in delta.findings} == {
        f.input.key for f in full.findings if f.input.source_id == "c"
    }
    assert all(
        f.input.source_kind == "comment" and f.input.source_id == "c" for f in delta.findings
    )
    assert all(f.evidence_ids == ["comment:c", "comment:p"] for f in delta.findings)
    assert set(calls[0][1]) == {"suspect_0"}
    assert calls[0][0]["image_evidence_ids"] == []
    assert [x["id"] for x in calls[0][0]["candidates"]] == ["e_01"]


def test_negative_failure_and_bad_parent(monkeypatch):
    run = RunEvidence(
        schema_version="h4wk.media-evidence/1",
        video_id="v",
        capture="20250101T000000",
        run_id="r_1",
        items=[],
    )
    child = Comment(id="c", parent_id="p", text="Không tên")

    def negative(p, state, questions, **kwargs):
        assert not state["candidates"]
        return Result({"answers": {name: {"noul": 0} for name in questions}}, "fake", "test", [])

    monkeypatch.setattr(runner.providers, "ask", negative)
    result = runner.analyze_comment_delta(run, child, None, [], [], [])
    assert not result.findings and len(result.calls) == 1
    with pytest.raises(ValueError):
        runner.analyze_comment_delta(run, child, Comment(id="wrong", text="x"), [], [], [])

    def fail(*args, **kwargs):
        raise ProviderFailure([{"provider": "fake"}])

    monkeypatch.setattr(runner.providers, "ask", fail)
    with pytest.raises(ProviderFailure):
        runner.analyze_comment_delta(run, child, None, [], [], [])
