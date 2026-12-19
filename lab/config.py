"""Experiment plan and local configuration loading/validation."""

from __future__ import annotations

import itertools
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

# Short research names -> ChampSim module directory names under prefetcher/.
PREFETCHER_ALIASES = {
    "no": "no",
    "next_line": "next_line",
    "stride": "ip_stride",
    "ampm": "va_ampm_lite",
    "spp": "spp_dev",
    "bop": "bop",
}

KNOWN_WORKLOADS = (
    "410.bwaves-945B",
    "429.mcf-217B",
    "433.milc-127B",
    "462.libquantum-1343B",
    "470.lbm-1274B",
    "471.omnetpp-188B",
)

# validation.required_metrics names (L2C prefetch counters, stored as `l2c_<name>`).
PREFETCH_METRICS = ("pf_requested", "pf_issued", "pf_useful", "pf_useless", "pf_late")

TRACE_EXTENSIONS = (".champsimtrace.xz", ".champsimtrace.gz", ".champsimtrace")


class ConfigError(ValueError):
    """Raised for invalid plans or local configuration."""


def _load_yaml(path: Path) -> dict:
    if not path.is_file():
        raise ConfigError(f"file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: YAML parse error: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    return data


def _positive_int(value, name: str) -> int:
    # bool is a subclass of int; reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"{name} must be a positive integer, got {value!r}")
    return value


def _non_negative_int(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"{name} must be a non-negative integer, got {value!r}")
    return value


def _prefetcher_name(value) -> str:
    # Unquoted `no` in YAML becomes False; accept it but normalize to "no".
    if value is False:
        return "no"
    if not isinstance(value, str):
        raise ConfigError(f"prefetcher entries must be strings, got {value!r}")
    return value.strip()


def _unique_list(values, name: str, known, normalize=lambda v: v) -> list[str]:
    if not isinstance(values, list) or not values:
        raise ConfigError(f"{name} must be a non-empty list")
    out = []
    for v in values:
        v = normalize(v)
        if not isinstance(v, str):
            raise ConfigError(f"{name} entries must be strings, got {v!r}")
        if v not in known:
            raise ConfigError(f"unknown {name[:-1]} {v!r}; known: {', '.join(known)}")
        if v in out:
            raise ConfigError(f"duplicate {name[:-1]} {v!r}")
        out.append(v)
    return out


@dataclass(frozen=True)
class Job:
    prefetcher: str
    module: str
    workload: str

    @property
    def job_id(self) -> str:
        return f"{self.prefetcher}__{self.workload}"


@dataclass
class Plan:
    id: str
    name: str
    description: str
    warmup: int
    simulation: int
    cores: int
    prefetchers: list[str]
    workloads: list[str]
    workers: int = 2
    retry: int = 0
    resume: bool = True
    budget_hours: float | None = None
    report: dict = field(default_factory=dict)
    git: dict = field(default_factory=dict)
    validation: dict = field(default_factory=dict)   # see parse_validation
    source: Path | None = None

    def modules(self) -> list[str]:
        return [PREFETCHER_ALIASES[p] for p in self.prefetchers]

    def jobs(self) -> list[Job]:
        return [Job(p, PREFETCHER_ALIASES[p], w)
                for p, w in itertools.product(self.prefetchers, self.workloads)]


def parse_validation(data) -> dict:
    """Normalized `validation:` section. Defaults (no section) are the lenient rules used
    for historical logs: a missing pf_late or an unusable baseline is only a warning.

    required_metrics: counters whose absence is an error.
    require_baseline: strict comparison; a missing, invalid or incompatible baseline is an
                      error and the comparison is excluded (speedup/coverage NA)."""
    data = {} if data is None else data
    if not isinstance(data, dict):
        raise ConfigError("validation must be a mapping")
    unknown = set(data) - {"required_metrics", "require_baseline"}
    if unknown:
        raise ConfigError(f"validation: unknown key(s) {', '.join(sorted(map(str, unknown)))}")
    metrics = data.get("required_metrics") or []
    if metrics:
        metrics = _unique_list(metrics, "validation.required_metrics", PREFETCH_METRICS)
    strict = data.get("require_baseline", False)
    if not isinstance(strict, bool):
        raise ConfigError(f"validation.require_baseline must be true or false, got {strict!r}")
    return {"required_metrics": metrics, "require_baseline": strict}


def parse_plan(data: dict, source: Path | None = None) -> Plan:
    exp = data.get("experiment") or {}
    sim = data.get("simulation") or {}
    exe = data.get("execution") or {}
    if not isinstance(exp, dict) or not exp.get("id"):
        raise ConfigError("experiment.id is required")

    budget = exe.get("budget_hours")
    if budget is not None and (isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget <= 0):
        raise ConfigError(f"execution.budget_hours must be a positive number, got {budget!r}")

    cores = _positive_int(sim.get("cores", 1), "simulation.cores")
    if cores != 1:
        raise ConfigError("simulation.cores: only single-core (1) is supported")

    for key in ("report", "git"):
        if not isinstance(data.get(key, {}) or {}, dict):
            raise ConfigError(f"{key} must be a mapping")

    prefetchers = _unique_list(data.get("prefetchers"), "prefetchers",
                               tuple(PREFETCHER_ALIASES), _prefetcher_name)
    validation = parse_validation(data.get("validation"))
    if validation["require_baseline"] and "no" not in prefetchers:
        raise ConfigError('validation.require_baseline needs the "no" prefetcher in the plan')

    return Plan(
        id=str(exp["id"]),
        name=str(exp.get("name", "")),
        description=str(exp.get("description", "")),
        warmup=_non_negative_int(sim.get("warmup"), "simulation.warmup"),
        simulation=_positive_int(sim.get("simulation"), "simulation.simulation"),
        cores=cores,
        prefetchers=prefetchers,
        workloads=_unique_list(data.get("workloads"), "workloads", KNOWN_WORKLOADS,
                               lambda v: v.strip() if isinstance(v, str) else v),
        workers=_positive_int(exe.get("workers", 2), "execution.workers"),
        retry=_non_negative_int(exe.get("retry", 0), "execution.retry"),
        resume=bool(exe.get("resume", True)),
        budget_hours=budget,
        report=data.get("report") or {},
        git=data.get("git") or {},
        validation=validation,
        source=source,
    )


_WIN_DRIVE = re.compile(r"^([A-Za-z]):[\\/](.*)$")
_WSL_UNC = re.compile(r"^[\\/]{2}wsl(?:\.localhost|\$)[\\/][^\\/]+(?:[\\/](.*))?$", re.IGNORECASE)


def normalize_path(text) -> Path:
    """Accept Windows-style paths given from Windows launchers while running in WSL:
    `experiments\\x.yaml`, `D:\\dir\\x.yaml` (-> /mnt/d/...) and
    `\\\\wsl.localhost\\<distro>\\home\\...` (-> /home/...). Existing paths are kept as-is."""
    s = str(text)
    if os.name == "nt" or Path(s).exists():
        return Path(s)
    m = _WSL_UNC.match(s)
    if m:
        return Path("/" + (m.group(1) or "").replace("\\", "/"))
    m = _WIN_DRIVE.match(s)
    if m:
        return Path(f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/"))
    return Path(s.replace("\\", "/"))


def load_plan(path) -> Plan:
    path = normalize_path(path)
    try:
        return parse_plan(_load_yaml(path), path)
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None


@dataclass
class LocalConfig:
    trace_root: Path | None = None
    traces: dict[str, Path] = field(default_factory=dict)
    make_jobs: int = 4
    output_dir: Path = REPO_ROOT / ".prefetchlab"
    workers: int = 1
    export_dir: Path | None = None
    git: dict = field(default_factory=dict)   # remote, branch, max_file_mb (publish)
    source: Path | None = None

    def trace_path(self, workload: str) -> Path | None:
        """Resolve a workload trace path; None if it does not exist."""
        if workload in self.traces:
            p = self.traces[workload]
            if not p.is_absolute() and self.trace_root:
                p = self.trace_root / p
            return p if p.is_file() else None
        if self.trace_root and self.trace_root.is_dir():
            for ext in TRACE_EXTENSIONS:
                p = self.trace_root / (workload + ext)
                if p.is_file():
                    return p
        return None


DEFAULT_LOCAL = REPO_ROOT / "lab.local.yaml"


def load_local(path=None) -> LocalConfig:
    """Load lab.local.yaml; missing file yields defaults (planning still works)."""
    path = Path(path) if path else DEFAULT_LOCAL
    if not path.is_file():
        return LocalConfig()
    data = _load_yaml(path)

    def _path(v):
        return Path(v).expanduser() if v else None

    traces = data.get("traces") or {}
    if not isinstance(traces, dict):
        raise ConfigError(f"{path}: traces must be a mapping of workload -> path")
    for wl in traces:
        if wl not in KNOWN_WORKLOADS:
            raise ConfigError(f"{path}: traces: unknown workload {wl!r}")

    out = _path(data.get("output_dir"))
    if out and not out.is_absolute():
        out = REPO_ROOT / out
    try:
        return LocalConfig(
            trace_root=_path(data.get("trace_root")),
            traces={k: Path(v).expanduser() for k, v in traces.items()},
            make_jobs=_positive_int(data.get("make_jobs", 4), "make_jobs"),
            output_dir=out or REPO_ROOT / ".prefetchlab",
            workers=_positive_int(data.get("workers", 1), "workers"),
            export_dir=_path(data.get("export_dir")),
            git=data.get("git") or {},
            source=path,
        )
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None
