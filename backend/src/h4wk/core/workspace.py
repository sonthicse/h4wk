import shutil
from pathlib import Path

from h4wk.core.db import get_engine


def init_workspace(data_dir: Path, config_dir: Path) -> list[Path]:
    data_dir.mkdir(parents=True, exist_ok=True)
    get_engine(data_dir)
    created: list[Path] = []
    for example in sorted(config_dir.glob("*.toml.example")):
        if example.name in {
            "entities.toml.example",
            "sources.toml.example",
            "watchlist.toml.example",
        }:
            continue
        target = example.with_suffix("")
        if not target.exists():
            shutil.copyfile(example, target)
            created.append(target)
    return created
