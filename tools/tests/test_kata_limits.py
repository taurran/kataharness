"""The limits of ``kata_limits``, with real processes that only sleep."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import kata_limits

HERE = str(Path(__file__).parent)
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows does not tell when a parent has ended")


def start(code: str, temp: Path, **more) -> subprocess.Popen:
    env = {name: value for name, value in os.environ.items() if name != "KATA_TEST_SLOT"}
    env.update(TMPDIR=str(temp), TEMP=str(temp), TMP=str(temp), PYTHONPATH=HERE)
    return subprocess.Popen([sys.executable, "-B", "-c", code], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, **more)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_these_tests_run_within_the_limits():
    assert os.environ["KATA_TEST_SLOT"] == "1" and kata_limits.SLOTS <= 4
    if hasattr(os, "nice"):
        assert os.nice(0) >= kata_limits.NICE


def test_one_process_too_many_waits_until_a_place_is_free(tmp_path):
    code = "import kata_limits, sys, time; kata_limits.apply(); print('in', flush=True); time.sleep(60)"
    running = [start(code, tmp_path) for _ in range(kata_limits.SLOTS)]
    late = None
    try:
        assert [process.stdout.readline() for process in running] == ["in\n"] * kata_limits.SLOTS
        late = start("import kata_limits; kata_limits.apply(); print('in', flush=True)", tmp_path)
        time.sleep(1.5)
        assert late.poll() is None
        running[0].kill()  # the system frees the place
        assert late.communicate(timeout=20)[0] == "in\n"
    finally:
        for process in filter(None, [*running, late]):
            process.kill()
            process.communicate()


@posix_only
@pytest.mark.parametrize("ending", ["parent gone", "too long"])
def test_a_process_stops_itself_and_what_it_started(tmp_path, ending):
    child = (
        "import kata_limits, subprocess, time; "
        f"kata_limits.TIMEOUT = {1 if ending == 'too long' else 60}; kata_limits.apply(); "
        "print(__import__('os').getpid(), subprocess.Popen(['sleep', '60'], start_new_session=True).pid, flush=True); time.sleep(60)"
    )
    parent = start(f"import subprocess, sys; sys.exit(subprocess.call([sys.executable, '-B', '-c', {child!r}]))", tmp_path)
    pids = [int(pid) for pid in parent.stdout.readline().split()]
    try:
        assert len(pids) == 2
        if ending == "parent gone":
            parent.kill()
        end = time.monotonic() + 20
        while any(map(alive, pids)) and time.monotonic() < end:
            time.sleep(0.2)
        assert not any(map(alive, pids))
    finally:
        for pid in filter(alive, pids):
            os.kill(pid, signal.SIGKILL)
        parent.kill()
        parent.communicate()
