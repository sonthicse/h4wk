import ctypes
import signal
import subprocess
import sys

from huey.bin.huey_consumer import consumer_main

QUEUES = ("default", "gpu")
_PR_SET_PDEATHSIG = 1


def _die_with_parent() -> None:
    ctypes.CDLL("libc.so.6", use_errno=True).prctl(_PR_SET_PDEATHSIG, signal.SIGTERM)


def start() -> list[subprocess.Popen]:
    procs: list[subprocess.Popen] = []
    try:
        for queue in QUEUES:
            procs.append(
                subprocess.Popen(
                    [sys.executable, "-m", "h4wk.jobs.worker", queue],
                    preexec_fn=_die_with_parent,
                )
            )
    except BaseException:
        stop(procs)
        raise
    return procs


def stop(procs: list[subprocess.Popen], timeout: float = 10) -> None:
    for p in procs:
        p.terminate()
    for p in procs:
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def main() -> None:
    queue = sys.argv[1] if len(sys.argv) > 1 else "default"
    if queue == "gpu":
        args = ["h4wk.jobs.queue.huey_gpu", "-w", "1"]
    else:
        from h4wk.jobs.lanes import worker_threads

        args = ["h4wk.jobs.queue.huey", "-w", str(worker_threads())]
    sys.argv = [sys.argv[0], *args]
    consumer_main()


if __name__ == "__main__":
    main()
