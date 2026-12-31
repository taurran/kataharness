"""The limits of ``kata_limits``, with real processes that only sleep."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import kata_limits
import pytest

HERE = str(Path(__file__).parent)
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows does not tell when a parent has ended")


def start(code: str, temp: Path, **more) -> subprocess.Popen:
    env = {name: value for name, value in os.environ.items() if name != "KATA_TEST_LIMITED"}
    env.update(TMPDIR=str(temp), TEMP=str(temp), TMP=str(temp), PYTHONPATH=HERE)
    return subprocess.Popen([sys.executable, "-B", "-c", code], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, **more)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_these_tests_run_within_the_limits():
    assert os.environ["KATA_TEST_LIMITED"] == "1"
    if hasattr(os, "nice"):
        assert os.nice(0) >= kata_limits.NICE


@pytest.mark.parametrize("busy, heat, first, waits", [
    (49, 0, False, False), (51, 0, False, True),  # by load
    (99, 0, True, False), (10, 1, True, False), (10, 1, False, True),  # one goes on
    (10, 2, True, True), (10, 3, False, True),  # heavy heat stops all
])
def test_the_rule(busy, heat, first, waits):
    assert kata_limits.must_wait(busy, heat, first, 50.0) is waits


def test_the_gauge_reads_this_machine(monkeypatch):
    idle, everything = kata_limits._ticks()
    assert 0 < idle < everything and kata_limits.heat() >= 0
    samples = iter([(0, 0), (20, 100), (120, 200)])  # 80 percent busy, then idle
    monkeypatch.setattr(kata_limits, "_ticks", lambda: next(samples))
    gauge = kata_limits.Gauge()
    gauge.update()
    assert gauge.busy == pytest.approx(40)
    gauge.update()
    assert gauge.busy == pytest.approx(20)


def test_while_busy_one_process_goes_on_and_the_next_follows_when_it_ends(tmp_path):
    code = (
        "import kata_limits, time; limits = kata_limits.apply(); limits.gauge.update = lambda: None; limits.gauge.busy = 99; "
        "limits.before_test(); print('in', flush=True); time.sleep(60)"
    )
    first = start(code, tmp_path)
    late = None
    try:
        assert first.stdout.readline() == "in\n"
        late = start(code.replace("time.sleep(60)", "pass"), tmp_path)
        time.sleep(2)
        assert late.poll() is None
        first.kill()  # the system frees the lock
        assert late.communicate(timeout=20)[0] == "in\n"
    finally:
        for process in filter(None, [first, late]):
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


def test_a_long_run_goes_on_and_a_test_that_hangs_is_named_and_stopped(tmp_path):
    """In a real pytest, which keeps what a test prints. The first five tests take longer together than one may."""
    real = Path(HERE, "conftest.py").read_text(encoding="utf-8")
    (tmp_path / "conftest.py").write_text(real + "\n\nkata_limits.TIMEOUT = 3\n", encoding="utf-8")
    (tmp_path / "test_slow.py").write_text(
        "import pytest, time\n"
        "@pytest.mark.parametrize('n', range(5))\n"
        "def test_short(n):\n"
        "    time.sleep(1)\n"
        "def test_hangs():\n"
        "    time.sleep(60)\n", encoding="utf-8")
    env = {name: value for name, value in os.environ.items() if name != "KATA_TEST_LIMITED"}
    env.update(TMPDIR=str(tmp_path), TEMP=str(tmp_path), TMP=str(tmp_path), PYTHONPATH=os.pathsep.join((str(HERE), str(Path(HERE).parent))))
    done = subprocess.run([sys.executable, "-B", "-m", "pytest", "-v", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), str(tmp_path)],
                          env=env, cwd=tmp_path, capture_output=True, text=True, timeout=50)
    assert done.stdout.count("PASSED") == 5, done.stdout + done.stderr
    assert done.returncode == kata_limits.EXIT_STOPPED
    assert "stops itself, because test_slow.py::test_hangs worked longer than 3 seconds" in done.stderr
