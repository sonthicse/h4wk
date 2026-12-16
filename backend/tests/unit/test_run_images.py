from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from h4wk.analysis import run_images
from h4wk.core.entities import snapshot_entities
from h4wk.media.run import FrameEvidence, RunEvidence


def image(color: int) -> bytes:
    ok, encoded = cv2.imencode(".png", np.full((8, 8, 3), color, dtype=np.uint8))
    assert ok
    return encoded.tobytes()


def run(items):
    return RunEvidence(
        schema_version="h4wk.media-evidence/1",
        video_id="v",
        capture="20250101T000000",
        run_id="r_test",
        items=items,
    )


def test_snapshot_matching_and_distinct_origins(
    client: TestClient, data_dir: Path, tmp_path: Path, monkeypatch
):
    client.post("/api/entities", json={"name": "A"})
    ref = client.post("/api/entities/e_01/refs/image", content=image(20)).json()
    client.post("/api/entities/e_01/refs/face", content=image(30))
    fingerprint = snapshot_entities()
    client.delete(ref["url"])
    client.patch("/api/entities/e_01", json={"name": "B"})
    capture, output = tmp_path / "capture", tmp_path / "run"
    capture.mkdir()
    output.mkdir()
    (capture / "same.png").write_bytes(image(40))
    (output / "same.png").write_bytes(image(80))
    seen = []

    def matcher(images, refs, *args):
        seen.append((images, refs))
        assert all("entity-snapshot-images" in str(p) for paths in refs.values() for p in paths)
        return [("e_01", key, (0, 0, 1, 1), 0.9) for key, _ in images] * 2

    monkeypatch.setattr(run_images.refimages, "match_refs", matcher)
    monkeypatch.setattr(run_images.faces, "match_faces", matcher)
    items = [
        FrameEvidence(id="thumbnail:same.png", frame="same.png", start=None),
        FrameEvidence(id="frame:same.png", frame="same.png", start=1),
    ]
    entities, images, matches = run_images.prepare_run_images(
        run(items), capture, output, fingerprint, embedder=object()
    )
    assert entities[0].name == "A"
    assert images[items[0].id].startswith(b"\xff\xd8")
    assert images[items[0].id] != images[items[1].id]
    assert matches == {item.id: ["e_01"] for item in items}
    assert len(seen) == 2
    assert seen[0][0] == [(items[0].id, capture / "same.png"), (items[1].id, output / "same.png")]


def test_missing_corrupt_and_escape(client: TestClient, data_dir: Path, tmp_path: Path):
    fingerprint = snapshot_entities()
    item = FrameEvidence(id="frame:x.jpg", frame="x.jpg", start=0)
    with pytest.raises((ValueError, OSError), match="image|Image"):
        run_images.prepare_run_images(
            run([item]), tmp_path, tmp_path, fingerprint, embedder=object()
        )
    for content in (b"bad", b""):
        (tmp_path / "x.jpg").write_bytes(content)
        with pytest.raises(ValueError, match="Invalid image") as error:
            run_images.prepare_run_images(
                run([item]), tmp_path, tmp_path, fingerprint, embedder=object()
            )
        assert str(tmp_path) not in str(error.value)
    root = tmp_path / "root"
    root.mkdir()
    (root / "x.jpg").symlink_to(data_dir / "outside")
    with pytest.raises(ValueError, match="path|Path"):
        run_images.prepare_run_images(run([item]), root, root, fingerprint, embedder=object())


def test_invalid_snapshot_ref_without_frames(client: TestClient, data_dir: Path, tmp_path: Path):
    client.post("/api/entities", json={"name": "A"})
    client.post("/api/entities/e_01/refs/image", content=b"\x89PNG\r\n\x1a\ninvalid")
    fingerprint = snapshot_entities()
    with pytest.raises(ValueError, match="Invalid image") as error:
        run_images.prepare_run_images(run([]), tmp_path, tmp_path, fingerprint, embedder=object())
    assert str(data_dir) not in str(error.value)


def test_no_images_or_refs_skip_matchers(
    client: TestClient, data_dir: Path, tmp_path: Path, monkeypatch
):
    fingerprint = snapshot_entities()

    def fail(*args):
        raise AssertionError("matcher called")

    monkeypatch.setattr(run_images.refimages, "match_refs", fail)
    monkeypatch.setattr(run_images.faces, "match_faces", fail)
    assert run_images.prepare_run_images(
        run([]), tmp_path, tmp_path, fingerprint, embedder=object()
    ) == ([], {}, {})
    (tmp_path / "x.png").write_bytes(image(1))
    item = FrameEvidence(id="frame:x.png", frame="x.png", start=0)
    _, images, matches = run_images.prepare_run_images(
        run([item]), tmp_path, tmp_path, fingerprint, embedder=object()
    )
    assert images[item.id].startswith(b"\xff\xd8")
    assert not matches
