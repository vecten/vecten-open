import importlib.util
import io
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).parents[3] / "scripts" / "preflight.py"
# A shell's background job starts with SIGINT ignored, the child inherits that, and Python then
# installs no Ctrl-C handler; preflight from a terminal has SIGINT live. Restoring it in the child
# itself avoids preexec_fn, which is unsafe in a threaded parent such as an xdist worker.
RUN_WITH_SIGINT_LIVE = (
    "import runpy, signal, sys; "
    "signal.signal(signal.SIGINT, signal.default_int_handler); "
    "sys.argv = sys.argv[1:]; "
    "runpy.run_path(sys.argv[0], run_name='__main__')"
)


@pytest.fixture(scope="module")
def preflight():
    spec = importlib.util.spec_from_file_location("preflight", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while the class is created.
    sys.modules["preflight"] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules["preflight"]


def fake_runner(preflight, codes):
    """Runs nothing: each target exits with its code from `codes`, after 2 s, logging one line."""
    calls = []

    def run(step, log, tick):
        calls.append(step.target)
        tick(1.0)
        return preflight.StepRun(
            exit_code=codes.get(step.target, 0), seconds=2.0, tail=(f"{step.target} output",)
        )

    return run, calls


def plain(preflight):
    stream = io.StringIO()
    return preflight.TerminalReporter(stream, color=False, live=False), stream


def test_every_step_passing_reports_each_and_a_passing_summary(preflight, tmp_path):
    run, calls = fake_runner(preflight, {})
    reporter, stream = plain(preflight)
    results = preflight.run_preflight(preflight.STEPS, run, tmp_path, reporter)
    assert calls == [s.target for s in preflight.STEPS]
    assert all(r.outcome is preflight.StepOutcome.PASSED for r in results)
    lines = stream.getvalue().splitlines()
    assert lines[0] == f"Preflight: CI's lint and unit jobs (logs in {tmp_path})"
    assert lines[2].startswith("[1/7] Sync the lock ") and lines[2].endswith("✓ passed   2.0s")
    assert lines[-1] == "✓ Preflight passed: 7 steps in 14.0s"


def test_a_failing_step_lets_the_rest_run_and_shows_its_log_tail(preflight, tmp_path):
    run, calls = fake_runner(preflight, {"lint": 1})
    reporter, stream = plain(preflight)
    results = preflight.run_preflight(preflight.STEPS, run, tmp_path, reporter)
    assert calls == [s.target for s in preflight.STEPS]
    assert preflight.exit_code(results) == 1
    out = stream.getvalue()
    assert "✗ FAILED   2.0s" in out
    assert f"── Ruff lint and format failed: end of {tmp_path / 'lint.log'}" in out
    assert "    lint output\n" in out
    assert out.splitlines()[-1] == (
        "✗ Preflight failed: Ruff lint and format (1 of 7 steps). Fix it and rerun make preflight."
    )


def test_a_failed_sync_skips_every_later_step(preflight, tmp_path):
    run, calls = fake_runner(preflight, {"sync": 2})
    reporter, stream = plain(preflight)
    results = preflight.run_preflight(preflight.STEPS, run, tmp_path, reporter)
    assert calls == ["sync"]
    assert [r.outcome for r in results[1:]] == [preflight.StepOutcome.SKIPPED] * 6
    assert "– skipped" in stream.getvalue()
    assert "6 skipped" in stream.getvalue().splitlines()[-1]


def test_a_live_terminal_redraws_the_line_with_the_elapsed_time(preflight, tmp_path):
    run, _ = fake_runner(preflight, {})
    stream = io.StringIO()
    reporter = preflight.TerminalReporter(stream, color=True, live=True)
    preflight.run_preflight(preflight.STEPS[:1], run, tmp_path, reporter)
    out = stream.getvalue()
    assert "\r[1/1] Sync the lock" in out and "1.0s" in out
    assert "\x1b[32m✓ passed\x1b[0m" in out


@pytest.mark.parametrize(
    ("seconds", "text"), [(0.04, "0.0s"), (12.34, "12.3s"), (59.96, "1m00s"), (259.2, "4m19s")]
)
def test_durations_read_as_seconds_then_minutes(preflight, seconds, text):
    assert preflight.format_duration(seconds) == text


def test_the_steps_are_makefile_targets(preflight):
    makefile = (SCRIPT.parents[1] / "Makefile").read_text()
    for step in preflight.STEPS:
        assert f"\n{step.target}:" in makefile, step.target


def test_a_timed_out_step_takes_its_whole_process_tree_down(preflight, tmp_path, monkeypatch):
    pidfile = tmp_path / "child.pid"
    fake_make = tmp_path / "make"
    fake_make.write_text('#!/bin/sh\nsleep 60 &\necho $! > "$PIDFILE"\nwait\n')
    fake_make.chmod(0o755)
    monkeypatch.setenv("PIDFILE", str(pidfile))

    # Advance the runner's clock past its deadline only once the real child is observable.
    def elapsed():
        return 2.0 if pidfile.exists() and pidfile.read_text().strip() else 0.0

    monkeypatch.setattr(preflight, "time", SimpleNamespace(monotonic=elapsed, sleep=time.sleep))
    runner = preflight.MakeTargetRunner(make=str(fake_make), timeout_seconds=1.0)
    run = runner(preflight.STEPS[0], tmp_path / "sync.log", lambda elapsed: None)
    assert run.exit_code == preflight.TIMED_OUT_EXIT
    assert "timed out" in run.tail[-1]
    child = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and alive(child):
        time.sleep(0.05)
    assert not alive(child)


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_a_signal_to_preflight_takes_the_running_steps_process_tree_down(tmp_path, signum):
    # A closed terminal or an IDE's stop button sends SIGHUP or SIGTERM, not Ctrl-C's SIGINT,
    # and the step runs in its own session, so nothing else would reach it.
    pidfile = tmp_path / "child.pid"
    fake_make = tmp_path / "make"
    fake_make.write_text('#!/bin/sh\nsleep 60 &\necho $! > "$PIDFILE"\nwait\n')
    fake_make.chmod(0o755)
    env = os.environ | {"MAKE": str(fake_make), "PIDFILE": str(pidfile)}
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            RUN_WITH_SIGINT_LIVE,
            str(SCRIPT),
            "--log-dir",
            str(tmp_path / "logs"),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text()):
            time.sleep(0.05)
        child = int(pidfile.read_text())
        process.send_signal(signum)
        assert process.wait(timeout=10) == 128 + signum
    finally:
        process.kill()
        process.wait()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and alive(child):
        time.sleep(0.05)
    assert not alive(child)


def test_a_signal_while_a_step_starts_takes_its_process_tree_down(preflight, tmp_path, monkeypatch):
    pidfile = tmp_path / "child.pid"
    fake_make = tmp_path / "make"
    fake_make.write_text('#!/bin/sh\nsleep 60 &\necho $! > "$PIDFILE"\nwait\n')
    fake_make.chmod(0o755)
    monkeypatch.setenv("PIDFILE", str(pidfile))
    popen = subprocess.Popen

    # The signal lands once the child runs and before the runner holds its process object.
    def interrupted_popen(*args, **kwargs):
        process = popen(*args, **kwargs)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text()):
            time.sleep(0.01)
        signal.raise_signal(signal.SIGINT)
        return process

    monkeypatch.setattr(preflight.subprocess, "Popen", interrupted_popen)
    runner = preflight.MakeTargetRunner(make=str(fake_make), timeout_seconds=30.0)
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        with pytest.raises(KeyboardInterrupt):
            runner(preflight.STEPS[0], tmp_path / "sync.log", lambda elapsed: None)
        assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    finally:
        signal.signal(signal.SIGINT, previous)
    child = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and alive(child):
        time.sleep(0.05)
    assert not alive(child)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_the_log_directory_loses_only_its_old_logs(preflight, tmp_path):
    (tmp_path / "old.log").write_text("previous run\n")
    (tmp_path / "keep.txt").write_text("not ours\n")
    preflight.prepare_log_dir(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.txt"]
    fresh = tmp_path / "new" / "dir"
    preflight.prepare_log_dir(fresh)
    assert fresh.is_dir()


@pytest.mark.parametrize(
    ("terminal", "environ", "expected"),
    [
        (True, {}, True),
        (True, {"NO_COLOR": "1"}, False),
        # no-color.org: only a non-empty value turns colour off.
        (True, {"NO_COLOR": ""}, True),
        (True, {"TERM": "dumb"}, False),
        (False, {}, False),
    ],
)
def test_colour_follows_the_terminal_and_no_color(preflight, terminal, environ, expected):
    assert preflight.wants_color(terminal=terminal, environ=environ) is expected
