from pathlib import Path

import pytest

from h4wk.core.workspace import init_workspace


def _make_examples(config_dir: Path) -> None:
    config_dir.mkdir()
    (config_dir / "sources.toml.example").write_text("# mẫu sources\n", encoding="utf-8")
    (config_dir / "ai.toml.example").write_text("# mẫu ai\n", encoding="utf-8")


def test_init_creates_data_dir(tmp_path: Path) -> None:
    _make_examples(tmp_path / "config")
    data_dir = tmp_path / "data"
    init_workspace(data_dir=data_dir, config_dir=tmp_path / "config")
    assert data_dir.is_dir()
    assert (data_dir / "index.db").is_file()


def test_init_copies_examples_to_toml(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    _make_examples(config_dir)
    init_workspace(data_dir=tmp_path / "data", config_dir=config_dir)
    assert (config_dir / "sources.toml").read_text(encoding="utf-8") == "# mẫu sources\n"
    assert (config_dir / "ai.toml").read_text(encoding="utf-8") == "# mẫu ai\n"


def test_init_does_not_overwrite_existing_toml(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    _make_examples(config_dir)
    (config_dir / "ai.toml").write_text("# cấu hình thật\n", encoding="utf-8")
    init_workspace(data_dir=tmp_path / "data", config_dir=config_dir)
    assert (config_dir / "ai.toml").read_text(encoding="utf-8") == "# cấu hình thật\n"


def test_stop_kills_stubborn_worker() -> None:
    import subprocess
    import sys

    from h4wk.jobs import worker

    stubborn = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal,time; signal.signal(15, signal.SIG_IGN); time.sleep(60)",
        ]
    )
    normal = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    worker.stop([stubborn, normal], timeout=1)
    assert stubborn.poll() is not None and normal.poll() is not None


def test_start_stops_first_worker_when_second_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import sys

    from h4wk.jobs import worker

    started: list[subprocess.Popen] = []
    real_popen = subprocess.Popen

    def popen(*args: object, **kwargs: object) -> subprocess.Popen:
        if started:
            raise OSError("cannot start second worker")
        started.append(real_popen([sys.executable, "-c", "import time; time.sleep(60)"]))
        return started[0]

    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    with pytest.raises(OSError):
        worker.start()
    assert started[0].poll() is not None
