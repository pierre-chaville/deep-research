"""Background jobs started from the web app: research runs and watch weeks.

The API starts the existing command line (`python -m gene_research ...`) as a separate process, so a
job runs exactly the code path an operator would, keeps running if the API reloads, and
writes its output to a log next to its files. The run and watch pages follow it by re-reading
those files.

Local and single-user: the feature is off unless GENE_RESEARCH_WEB_LAUNCH=1, one job runs at a time,
and spend is capped per run and per day. The API only ever stops a process it started.
"""

import os
import subprocess
import sys
import threading
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, time
from pathlib import Path

from .database import ROOT, setting

OVERRUN = 1.1  # the research agent's hard stop is at 110 % of its cost budget
DEFAULT_MAX_RUN_COST_USD = 5.0
DEFAULT_DAILY_COST_USD = 10.0


class LaunchError(Exception):
    """A refused launch or stop, with the HTTP status the API answers."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class LaunchSettings:
    enabled: bool
    max_run_cost_usd: float
    daily_cost_usd: float


def _dollars(name: str, default: float) -> float:
    raw = setting(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be an amount in US dollars, got {raw!r}.") from None
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero.")
    return value


def launch_settings() -> LaunchSettings:
    """Raises ValueError when a ceiling in .env is not a positive number."""
    return LaunchSettings(
        enabled=setting("GENE_RESEARCH_WEB_LAUNCH") == "1",
        max_run_cost_usd=_dollars("GENE_RESEARCH_WEB_MAX_COST_USD", DEFAULT_MAX_RUN_COST_USD),
        daily_cost_usd=_dollars("GENE_RESEARCH_WEB_DAILY_COST_USD", DEFAULT_DAILY_COST_USD),
    )


def spawn(args: list[str], log: Path) -> subprocess.Popen:
    """Start `python -m gene_research <args>` in the repository, detached from the API's console."""
    log.parent.mkdir(parents=True, exist_ok=True)
    options: dict = {}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        options["start_new_session"] = True
    env = os.environ | {"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    with log.open("ab") as output:
        return subprocess.Popen(
            [sys.executable, "-m", "gene_research", *args],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            **options,
        )


@dataclass
class Job:
    kind: str  # "research", "resume" or "watch"
    key: str  # run ID or ISO week
    disease: str
    max_cost_usd: float
    log: Path
    process: subprocess.Popen
    started_at: datetime

    def describe(self) -> dict:
        code = self.process.poll()
        return {
            "kind": self.kind,
            "key": self.key,
            "disease": self.disease,
            "max_cost_usd": self.max_cost_usd,
            "started_at": self.started_at.isoformat(),
            "running": code is None,
            "exit_code": code,
            "log_tail": tail(self.log),
        }


class Jobs:
    """The job this API started last; only one runs at a time."""

    def __init__(self, spawner=spawn):
        self.spawner = spawner
        self.lock = threading.Lock()
        self.last: Job | None = None

    def active(self) -> Job | None:
        return self.last if self.last and self.last.process.poll() is None else None

    def start(
        self, kind: str, key: str, disease: str, args: list[str], log: Path, max_cost_usd: float
    ) -> Job:
        with self.lock:
            if job := self.active():
                raise LaunchError(
                    409, f"The {job.kind} job {job.key} is still running. Wait or stop it first."
                )
            process = self.spawner(args, log)
            self.last = Job(kind, key, disease, max_cost_usd, log, process, datetime.now(UTC))
            return self.last

    def stop(self) -> Job:
        with self.lock:
            job = self.active()
            if job is None:
                raise LaunchError(409, "No job started from the web app is running.")
            job.process.terminate()
            try:
                job.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                job.process.kill()
            return job


JOBS = Jobs()


def tail(path: Path, lines: int = 40) -> list[str] | None:
    """The last lines of a log, or None when it does not exist."""
    if not path.exists():
        return None
    with path.open(encoding="utf-8", errors="replace") as file:
        return [line.rstrip("\n") for line in deque(file, maxlen=lines)]


def start_of_day() -> datetime:
    return datetime.combine(datetime.now(UTC).date(), time(), UTC)


def check_daily(settings: LaunchSettings, spent_today: float, worst_case: float) -> None:
    if spent_today + worst_case > settings.daily_cost_usd:
        raise LaunchError(
            409,
            f"Spent today ${spent_today:.2f}; this job may spend up to ${worst_case:.2f}, over "
            f"the daily ceiling of ${settings.daily_cost_usd:.2f} (GENE_RESEARCH_WEB_DAILY_COST_USD).",
        )
