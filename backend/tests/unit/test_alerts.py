import pytest
from sqlalchemy import create_engine

from h4wk.alerts import service
from h4wk.alerts.service import Changed, FindingInput, apply, current_version, decide, detail, mark


def finding(source, severity, content="evidence"):
    return FindingInput(
        source_kind="comment",
        source_id=source,
        location="body",
        content=content,
        entity="entity",
        category="hate",
        severity=severity,
    )


def test_apply_in_transaction_and_review(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'alerts.db'}")
    service.ensure_schema(engine)
    monkeypatch.setattr(service, "_engine", lambda: engine)
    original = finding("1", "high")
    alert = apply("video", [original], 0, complete=True)
    alert = decide("video", "false_positive", "user:analyst", "", alert.version)

    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        result = service.apply_in(
            conn, "video", [finding("2", "critical")], alert.version, complete=True
        )
        assert result.status == "pending"
        conn.rollback()
    assert detail("video") == alert
    assert current_version("video") == alert.version

    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        with pytest.raises(Changed):
            service.apply_in(conn, "video", [], alert.version - 1, complete=True)
        result = service.apply_in(
            conn, "video", [finding("2", "medium")], alert.version, complete=False
        )
        assert result.status == "false_positive"
        assert len(result.findings) == 2
        result = service.apply_in(conn, "video", [], result.version, complete=False)
        assert result.active
        result = service.apply_in(
            conn, "video", [finding("3", "critical")], result.version, complete=False
        )
        assert result.status == "pending"
        result = service.apply_in(conn, "video", [], result.version, complete=True)
        assert not result.active
    assert detail("video") == result
    assert len(result.decisions) == 1


def test_apply_in_clean_rollback(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'alerts.db'}")
    service.ensure_schema(engine)
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        assert service.apply_in(conn, "clean", [], 0, complete=True) is None
        assert service.version_in(conn, "clean") == 1
        conn.rollback()
    with engine.connect() as conn:
        assert service.version_in(conn, "clean") == 0


def test_escalation_and_history(data_dir):
    alert = apply("video", [finding("1", "high")], expected_version=0, complete=True)
    assert (alert.status, alert.severity, alert.version) == ("pending", "high", 1)
    alert = decide("video", "false_positive", "user:analyst", "mistake", alert.version)
    assert alert.severity is None
    assert alert.decisions[0].severity == "high"
    alert = apply("video", [finding("2", "medium")], alert.version, complete=False)
    assert (alert.status, alert.severity) == ("false_positive", "medium")
    alert = apply("video", [finding("3", "critical")], alert.version, complete=False)
    assert (alert.status, alert.severity) == ("pending", "critical")
    alert = decide("video", "confirmed", "user:analyst", "", alert.version)
    alert = apply("video", [finding("4", "critical")], alert.version, complete=False)
    assert alert.status == "confirmed"
    assert [d.status for d in alert.decisions] == ["false_positive", "confirmed"]
    assert detail("video") == alert


def test_replacement_and_stale(data_dir):
    original = finding("1", "high")
    alert = apply("video", [original], 0, complete=True)
    alert = mark("video", original.key, True, alert.version)
    alert = apply("video", [original], alert.version, complete=True)
    assert alert.findings[0].false_positive
    with pytest.raises(Changed):
        apply("video", [], alert.version - 1, complete=True)
    with pytest.raises(Changed):
        decide("video", "confirmed", "user:analyst", "", alert.version - 1)
    with pytest.raises(Changed):
        mark("video", original.key, False, alert.version - 1)
    alert = apply("video", [], alert.version, complete=False)
    assert alert.active
    alert = apply("video", [], alert.version, complete=True)
    assert not alert.active
    assert alert.decisions == []
    alert = apply(
        "video", [finding("1", "medium", content="changed")], alert.version, complete=True
    )
    assert alert.active and not alert.findings[0].false_positive


def test_same_identity_changed_severity_preserves_mark(data_dir):
    original = finding("1", "high")
    alert = apply("video", [original], 0, complete=True)
    alert = decide("video", "false_positive", "user:analyst", "", alert.version)
    assert alert.active and alert.severity is None
    changed = finding("1", "critical")
    assert changed.key == original.key
    alert = apply("video", [changed], alert.version, complete=True)
    assert alert.status == "false_positive"
    assert alert.severity is None
    assert alert.findings[0].finding.severity == "critical"
    assert alert.findings[0].false_positive
    alert = mark("video", changed.key, False, alert.version)
    assert alert.severity == "critical"
    assert alert.status == "false_positive"


def test_clean_video_has_no_alert(data_dir):
    assert current_version("clean") == 0
    assert apply("clean", [], 0, complete=True) is None
    assert detail("clean") is None
    assert current_version("clean") == 1
    with pytest.raises(Changed):
        apply("clean", [finding("1", "high")], 0, complete=True)
    assert detail("clean") is None
    alert = apply("clean", [finding("1", "high")], 1, complete=True)
    assert alert.version == 2


@pytest.mark.parametrize("status", ["false_positive", "confirmed", "needs_evidence"])
def test_review_without_current_severity_keeps_previous_threshold(data_dir, status):
    alert = apply("video", [finding("1", "high")], 0, complete=True)
    alert = decide("video", "false_positive", "user:analyst", "", alert.version)
    alert = decide("video", status, "user:analyst", "", alert.version)
    assert [decision.severity for decision in alert.decisions] == ["high", None]
    alert = apply("video", [finding("2", "medium")], alert.version, complete=False)
    assert alert.status == status
    alert = apply("video", [finding("3", "critical")], alert.version, complete=False)
    assert alert.status == "pending"


def test_review_without_any_threshold_reopens_on_new_finding(data_dir):
    original = finding("1", "high")
    alert = apply("video", [original], 0, complete=True)
    alert = mark("video", original.key, True, alert.version)
    alert = decide("video", "confirmed", "user:analyst", "", alert.version)
    assert alert.decisions[-1].severity is None
    alert = apply("video", [finding("2", "low")], alert.version, complete=False)
    assert alert.status == "pending"
