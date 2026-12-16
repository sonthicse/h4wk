from h4wk.analysis.normalize import matches_name


def groups(items, timeline):
    """Giới hạn mỗi lô tám căn cứ; không bỏ sót bằng chứng ngoài timeline."""
    segments = [[] for _ in timeline.segments]
    other = []
    comments = []
    for item in items:
        if item["kind"] == "comment":
            comments.append(item)
        elif item.get("start") is not None:
            index = next(
                (
                    i
                    for i, segment in enumerate(timeline.segments)
                    if segment.start <= item["start"] < segment.end
                ),
                None,
            )
            if index is None:
                other.append(item)
            else:
                segments[index].append(item)
        else:
            other.append(item)
    for segment in segments:
        segment.sort(key=lambda item: (item["start"], item["kind"], item["id"]))
    # ponytail: Tám căn cứ mỗi lô; điều chỉnh khi có benchmark ngữ cảnh thực.
    for index, segment in enumerate(segments):
        for i in range(0, len(segment), 6):
            before = segment[i - 1 : i] if i else segments[index - 1][-1:] if index else []
            after = (
                segment[i + 6 : i + 7]
                if i + 6 < len(segment)
                else segments[index + 1][:1]
                if index + 1 < len(segments)
                else []
            )
            primary = segment[i : i + 6]
            yield [*before, *primary, *after], {item["id"] for item in primary}
    thumbnails = {}
    metadata = []
    for item in other:
        if item.get("frame"):
            thumbnails.setdefault(item["frame"], []).append(item)
        else:
            metadata.append(item)
    for batch in [metadata, *thumbnails.values()]:
        for i in range(0, len(batch), 8):
            part = batch[i : i + 8]
            yield part, {item["id"] for item in part}
    by_id = {item["id"]: item for item in comments}
    for item in comments:
        parent = by_id.get(f"comment:{item['parent_id']}")
        yield ([item, parent] if parent else [item]), {item["id"]}


def candidates(items, entities, matches):
    texts = [item.get("text", "") for item in items]
    matched = {entity_id for ids in matches.values() for entity_id in ids}
    return [
        entity.model_dump(mode="json")
        for entity in entities
        if entity.id in matched
        or any(
            matches_name(text, [entity.name, *entity.aliases], entity.abbreviations)
            for text in texts
        )
    ]
