from pathlib import Path

import pytest

from h4wk.core.workspace import init_workspace


def _make_examples(config_dir: Path) -> None:
    config_dir.mkdir()
    (config_dir / "sources.toml.example").write_text("# mẫu sources\n", encoding="utf-8")
    (config_dir / "ai.toml.example").write_text("# mẫu ai\n", encoding="utf-8")
    (config_dir / "entities.toml.example").write_text("# mẫu entity\n", encoding="utf-8")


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
    assert not (config_dir / "sources.toml").exists()
    assert (config_dir / "ai.toml").read_text(encoding="utf-8") == "# mẫu ai\n"
    assert not (config_dir / "entities.toml").exists()


def test_init_does_not_overwrite_existing_toml(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    _make_examples(config_dir)
    (config_dir / "ai.toml").write_text("# cấu hình thật\n", encoding="utf-8")
    (config_dir / "sources.toml").write_text("# nguồn cũ\n", encoding="utf-8")
    init_workspace(data_dir=tmp_path / "data", config_dir=config_dir)
    assert (config_dir / "ai.toml").read_text(encoding="utf-8") == "# cấu hình thật\n"
    assert (config_dir / "sources.toml").read_text(encoding="utf-8") == "# nguồn cũ\n"


def test_stop_kills_stubborn_worker() -> None:
    import subprocess
    import sys

    from h4wk.jobs import worker

    stubborn = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal,time; signal.signal(15, signal.SIG_IGN); time.sleep(60)",
        ],
        start_new_session=True,
    )
    normal = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
    )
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
        started.append(
            real_popen(
                [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
            )
        )
        return started[0]

    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    with pytest.raises(OSError):
        worker.start()
    assert started[0].poll() is not None


def test_start_puts_each_worker_in_own_process_group(monkeypatch: pytest.MonkeyPatch) -> None:
    from h4wk.jobs import worker

    calls: list[dict] = []
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **kw: calls.append(kw))
    worker.start()
    assert calls and all(kw.get("start_new_session") for kw in calls)


def test_stop_kills_job_subprocess_left_by_worker(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys
    import time

    from h4wk.jobs import worker

    pid_file = tmp_path / "child.pid"
    code = (
        "import subprocess,sys,time;"
        "c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']);"
        f"open({str(pid_file)!r},'w',encoding='utf-8').write(str(c.pid));"
        "time.sleep(60)"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)
    child = int(pid_file.read_text(encoding="utf-8"))
    worker.stop([proc], timeout=1)
    for _ in range(40):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.kill(child, 9)
        pytest.fail("subprocess của job vẫn chạy sau khi dừng worker")


def test_stop_does_not_sigterm_job_subprocess(tmp_path: Path) -> None:
    import subprocess
    import sys
    import time

    from h4wk.jobs import worker

    ready, marker = tmp_path / "ready", tmp_path / "got-sigterm"
    child = (
        "import signal,time,pathlib;"
        f"signal.signal(15, lambda *a: pathlib.Path({str(marker)!r}).touch());"
        f"pathlib.Path({str(ready)!r}).touch();"
        "time.sleep(60)"
    )
    code = (
        "import subprocess,sys,time;"
        f"subprocess.Popen([sys.executable,'-c',{child!r}]);"
        "time.sleep(60)"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    for _ in range(100):
        if ready.exists():
            break
        time.sleep(0.05)
    worker.stop([proc], timeout=1)
    time.sleep(0.3)
    assert not marker.exists()
