#!/usr/bin/env python3
"""Run CI's lint and unit jobs as Makefile targets, one readable line per step and a summary."""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import FrameType
from typing import Protocol, TextIO

TAIL_LINES = 30
STEP_TIMEOUT_SECONDS = 30 * 60
TICK_SECONDS = 1.0
POLL_SECONDS = 0.2
STOP_GRACE_SECONDS = 5.0
TIMED_OUT_EXIT = 124
INTERRUPTED_EXIT = 130
SIGNAL_EXIT_BASE = 128
# A step that exits 0 but could not do its check prints a line starting with this. An exit code
# cannot say it: make turns every failing one into 2.
WARNING_PREFIX = "preflight warning: "
# A closed terminal or an IDE's stop button sends these; the step runs in its own session, so
# without a handler its processes outlive preflight.
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)
GREEN, RED, YELLOW = "\x1b[32m", "\x1b[31m", "\x1b[33m"
DIM, RESET, CLEAR_LINE = "\x1b[2m", "\x1b[0m", "\x1b[K"


class StepOutcome(Enum):
    PASSED = "passed"
    WARNED = "warned"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class Step:
    target: str
    title: str
    stops_the_rest: bool = False


# The base check comes first: every other step checks this branch alone, while CI checks its
# merge with the base, so without the base's commits their results say little about CI. It needs
# no synced environment. Sync comes next: every later step runs in the environment it installs.
STEPS = (
    Step("base", "Branch has its base's commits", stops_the_rest=True),
    Step("sync", "Sync the lock", stops_the_rest=True),
    Step("lint", "Ruff lint and format"),
    Step("types", "ty type check"),
    Step("comments", "Comment lint on this branch"),
    Step("wheels", "Release wheel contracts"),
    Step("versions", "Versions table"),
    Step("test", "Unit tests"),
)


@dataclass(frozen=True, slots=True)
class StepRun:
    exit_code: int
    seconds: float
    tail: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StepResult:
    step: Step
    outcome: StepOutcome
    seconds: float
    log: Path
    tail: tuple[str, ...]


class StepRunner(Protocol):
    def __call__(self, step: Step, log: Path, tick: Callable[[float], None]) -> StepRun: ...


class Reporter(Protocol):
    def begin(self, steps: Sequence[Step], log_dir: Path) -> None: ...
    def started(self, index: int, step: Step) -> None: ...
    def ticked(self, elapsed: float) -> None: ...
    def finished(self, index: int, result: StepResult) -> None: ...
    def summarise(self, results: Sequence[StepResult]) -> None: ...


def format_duration(seconds: float) -> str:
    if round(seconds, 1) < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}m{rest:02d}s"


def exit_code(results: Sequence[StepResult]) -> int:
    clean = (StepOutcome.PASSED, StepOutcome.WARNED)
    return 0 if all(r.outcome in clean for r in results) else 1


def warnings_in(tail: Sequence[str]) -> list[str]:
    return [line.removeprefix(WARNING_PREFIX) for line in tail if line.startswith(WARNING_PREFIX)]


def run_preflight(
    steps: Sequence[Step], runner: StepRunner, log_dir: Path, reporter: Reporter
) -> list[StepResult]:
    """Run every step in order; only a failed step marked `stops_the_rest` skips the others."""
    reporter.begin(steps, log_dir)
    results: list[StepResult] = []
    stopped = False
    for index, step in enumerate(steps, start=1):
        log = log_dir / f"{step.target}.log"
        if stopped:
            result = StepResult(step, StepOutcome.SKIPPED, 0.0, log, ())
        else:
            reporter.started(index, step)
            run = runner(step, log, reporter.ticked)
            result = StepResult(step, _outcome(run), run.seconds, log, run.tail)
            stopped = step.stops_the_rest and result.outcome is StepOutcome.FAILED
        results.append(result)
        reporter.finished(index, result)
    reporter.summarise(results)
    return results


def _outcome(run: StepRun) -> StepOutcome:
    if run.exit_code:
        return StepOutcome.FAILED
    return StepOutcome.WARNED if warnings_in(run.tail) else StepOutcome.PASSED


class TerminalReporter:
    """One aligned line per step; on a live terminal the running line shows its elapsed time."""

    def __init__(self, stream: TextIO, *, color: bool, live: bool) -> None:
        self._stream = stream
        self._color = color
        self._live = live
        self._total = 0
        self._width = 0
        self._running = ""

    def begin(self, steps: Sequence[Step], log_dir: Path) -> None:
        self._total = len(steps)
        self._width = max(len(self._label(i, s)) for i, s in enumerate(steps, start=1)) + 4
        self._write(f"Preflight: CI's lint and unit jobs (logs in {log_dir})\n\n")

    def started(self, index: int, step: Step) -> None:
        self._running = self._prefix(index, step)
        if self._live:
            self._write(f"\r{self._running}")

    def ticked(self, elapsed: float) -> None:
        if self._live:
            elapsed_text = self._paint(DIM, format_duration(elapsed))
            self._write(f"\r{self._running} {elapsed_text}{CLEAR_LINE}")

    def finished(self, index: int, result: StepResult) -> None:
        line = f"{self._prefix(index, result.step)} {self._mark(result)}"
        self._write(f"\r{line}{CLEAR_LINE}\n" if self._live else f"{line}\n")

    def summarise(self, results: Sequence[StepResult]) -> None:
        failed = [r for r in results if r.outcome is StepOutcome.FAILED]
        skipped = [r for r in results if r.outcome is StepOutcome.SKIPPED]
        warned = [r for r in results if r.outcome is StepOutcome.WARNED]
        for message in (m for r in warned for m in warnings_in(r.tail)):
            self._write(f"\n{self._paint(YELLOW, '!')} {message}\n")
        for result in failed:
            self._write(f"\n── {result.step.title} failed: end of {result.log}\n")
            self._write("".join(f"    {line}\n" for line in result.tail))
        if not failed and not skipped:
            total = format_duration(sum(r.seconds for r in results))
            noun = "warning" if len(warned) == 1 else "warnings"
            caveat = f" with {len(warned)} {noun}" if warned else ""
            passed = f"Preflight passed{caveat}: {len(results)} steps in {total}"
            self._write(f"\n{self._paint(GREEN, '✓')} {passed}\n")
            return
        titles = ", ".join(r.step.title for r in failed)
        line = f"Preflight failed: {titles} ({len(failed)} of {len(results)} steps)"
        if skipped:
            line += f", {len(skipped)} skipped"
        self._write(f"\n{self._paint(RED, '✗')} {line}. Fix it and rerun make preflight.\n")

    def _label(self, index: int, step: Step) -> str:
        return f"[{index}/{self._total}] {step.title}"

    def _prefix(self, index: int, step: Step) -> str:
        return f"{self._label(index, step)} ".ljust(self._width, ".")

    def _mark(self, result: StepResult) -> str:
        duration = f"{format_duration(result.seconds):>6}"
        if result.outcome is StepOutcome.PASSED:
            return f"{self._paint(GREEN, '✓ passed')} {duration}"
        if result.outcome is StepOutcome.WARNED:
            return f"{self._paint(YELLOW, '! warning')} {duration}"
        if result.outcome is StepOutcome.FAILED:
            return f"{self._paint(RED, '✗ FAILED')} {duration}"
        return self._paint(DIM, "– skipped")

    def _paint(self, color: str, text: str) -> str:
        return f"{color}{text}{RESET}" if self._color else text

    def _write(self, text: str) -> None:
        self._stream.write(text)
        self._stream.flush()


class MakeTargetRunner:
    """Runs `<make> <target>` with its output in the step's log, ticking the elapsed seconds."""

    def __init__(self, make: str, timeout_seconds: float) -> None:
        self._make = make
        self._timeout_seconds = timeout_seconds

    def __call__(self, step: Step, log: Path, tick: Callable[[float], None]) -> StepRun:
        started = time.monotonic()
        last_tick = 0.0
        with log.open("w") as out:
            # Its own session, so a timeout or Ctrl-C stops uv, pytest and the xdist workers
            # under make too, not only make.
            process: subprocess.Popen[bytes] | None = None
            try:
                with _signals_held():
                    process = subprocess.Popen(
                        [self._make, "--no-print-directory", step.target],
                        stdin=subprocess.DEVNULL,
                        stdout=out,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                while process.poll() is None:
                    elapsed = time.monotonic() - started
                    if elapsed > self._timeout_seconds:
                        _stop_tree(process)
                        out.write(f"\npreflight: {step.target} timed out after {elapsed:.0f}s\n")
                        out.flush()
                        return StepRun(TIMED_OUT_EXIT, elapsed, read_tail(log))
                    if elapsed - last_tick >= TICK_SECONDS:
                        last_tick = elapsed
                        tick(elapsed)
                    time.sleep(POLL_SECONDS)
            except BaseException:
                if process is not None:
                    _stop_tree(process)
                raise
        return StepRun(process.returncode, time.monotonic() - started, read_tail(log))


@contextmanager
def _signals_held() -> Generator[None]:
    """Deliver Ctrl-C and the stop signals on exit, once the caller can stop what it started."""
    held: list[int] = []
    # An ignored signal stays ignored: exec resets a handler to the default, not to ignore.
    previous = {
        signum: handler
        for signum in (signal.SIGINT, *STOP_SIGNALS)
        if (handler := signal.getsignal(signum)) is not signal.SIG_IGN
    }
    for signum in previous:
        signal.signal(signum, lambda received, _frame: held.append(received))
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    for signum in held:
        signal.raise_signal(signum)


def _stop_tree(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=STOP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    except ProcessLookupError:
        process.wait()


def read_tail(log: Path) -> tuple[str, ...]:
    return tuple(log.read_text(errors="replace").splitlines()[-TAIL_LINES:])


def wants_color(*, terminal: bool, environ: Mapping[str, str]) -> bool:
    """Colour on a real terminal, unless NO_COLOR holds a value (no-color.org)."""
    return terminal and environ.get("TERM") != "dumb" and not environ.get("NO_COLOR")


def prepare_log_dir(log_dir: Path) -> None:
    """Create `log_dir`, removing only the previous run's logs: the path is the caller's."""
    log_dir.mkdir(parents=True, exist_ok=True)
    for old in log_dir.glob("*.log"):
        old.unlink()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-dir", type=Path, required=True, help="where each step's log goes")
    args = parser.parse_args(argv)
    log_dir: Path = args.log_dir
    prepare_log_dir(log_dir)
    live = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    color = wants_color(terminal=sys.stdout.isatty(), environ=os.environ)
    reporter = TerminalReporter(sys.stdout, color=color, live=live)
    # The make that ran `make preflight`, so `gmake preflight` runs every step under gmake.
    runner = MakeTargetRunner(os.environ.get("MAKE", "make"), STEP_TIMEOUT_SECONDS)
    for signum in STOP_SIGNALS:
        signal.signal(signum, _raise_stopped)
    try:
        results = run_preflight(STEPS, runner, log_dir, reporter)
    except KeyboardInterrupt:
        sys.stdout.write("\npreflight: interrupted\n")
        return INTERRUPTED_EXIT
    except Stopped as stopped:
        sys.stdout.write(f"\npreflight: stopped by {signal.Signals(stopped.signum).name}\n")
        return SIGNAL_EXIT_BASE + stopped.signum
    return exit_code(results)


class Stopped(BaseException):
    """A stop signal, raised so the runner's cleanup takes the step's process group down."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


def _raise_stopped(signum: int, _frame: FrameType | None) -> None:
    raise Stopped(signum)


if __name__ == "__main__":
    sys.exit(main())
