from h4wk.media.run import FrameEvidence


def collect(run, data, images, matches):
    if data.video is None or data.video.id != run.video_id:
        raise ValueError("Evidence video does not match capture")
    items = [item.model_dump(mode="json") for item in run.items]
    items.extend(
        [
            {"id": "metadata:title", "kind": "title", "text": data.video.title},
            {"id": "metadata:description", "kind": "description", "text": data.video.description},
        ]
    )
    items.extend(
        {"id": f"comment:{c.id}", "kind": "comment", "text": c.text, "parent_id": c.parent_id}
        for c in data.comments
    )
    ids = [item["id"] for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate evidence id")
    frames = {item.id for item in run.items if isinstance(item, FrameEvidence)}
    if set(images) - frames or set(matches) - frames:
        raise ValueError("Unknown frame evidence id")
    image_paths = {
        (item.frame, item.start is None)
        for item in run.items
        if isinstance(item, FrameEvidence) and images.get(item.id)
    }
    for item in run.items:
        if hasattr(item, "frame") and (item.frame, item.start is None) not in image_paths:
            raise ValueError(f"Missing image for evidence {item.id}: {item.frame}")
    return items
