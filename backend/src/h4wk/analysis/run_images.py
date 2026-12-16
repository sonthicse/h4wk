from pathlib import Path

import cv2
import numpy as np

from h4wk.analysis import faces, refimages
from h4wk.core.config import data_dir
from h4wk.core.entities import Entity, load_snapshot
from h4wk.media.run import FrameEvidence, RunEvidence


def _contained(root: Path, relative: str) -> Path:
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Image path outside root")
    return path


def _jpeg(path: Path) -> bytes:
    try:
        content = path.read_bytes()
    except OSError:
        raise ValueError("Cannot read image") from None
    try:
        image = cv2.imdecode(np.frombuffer(content, dtype=np.uint8), cv2.IMREAD_COLOR)
    except cv2.error:
        raise ValueError("Invalid image") from None
    if image is None:
        raise ValueError("Invalid image")
    if content.startswith(b"\xff\xd8\xff"):
        return content
    try:
        ok, encoded = cv2.imencode(".jpg", image)
    except cv2.error:
        raise ValueError("Cannot encode image") from None
    if not ok:
        raise ValueError("Cannot encode image")
    return encoded.tobytes()


def prepare_run_images(
    run: RunEvidence, capture_dir: Path, run_dir: Path, entity_fingerprint: str, *, embedder
) -> tuple[list[Entity], dict[str, bytes], dict[str, list[str]]]:
    try:
        snapshot = load_snapshot(entity_fingerprint)
    except OSError:
        raise ValueError("Cannot read snapshot image") from None
    entities = [Entity.model_validate(item["entity"]) for item in snapshot]
    refs: dict[str, dict[str, list[Path]]] = {"image": {}, "face": {}}
    for item, entity in zip(snapshot, entities, strict=True):
        for kind in refs:
            paths = [_contained(data_dir(), ref["path"]) for ref in item["refs"][kind]]
            for path in paths:
                _jpeg(path)
            if paths:
                refs[kind][entity.id] = paths

    images: dict[str, bytes] = {}
    paths = []
    for item in run.items:
        if not isinstance(item, FrameEvidence):
            continue
        if item.id == f"thumbnail:{item.frame}" and item.start is None:
            root = capture_dir
        elif item.id == f"frame:{item.frame}" and item.start is not None:
            root = run_dir
        else:
            raise ValueError(f"Invalid frame evidence ID: {item.id}")
        path = _contained(root, item.frame)
        images[item.id] = _jpeg(path)
        paths.append((item.id, path))

    matches: dict[str, list[str]] = {}
    if paths:
        results = []
        if refs["image"]:
            results.extend(refimages.match_refs(paths, refs["image"], embedder))
        if refs["face"]:
            results.extend(faces.match_faces(paths, refs["face"]))
        for entity_id, evidence_id, _bbox, _score in results:
            ids = matches.setdefault(evidence_id, [])
            if entity_id not in ids:
                ids.append(entity_id)
    return entities, images, matches
