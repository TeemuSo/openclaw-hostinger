"""Read this disposable worker's cgroup. Never infer OOM from a process exit."""
import os
from pathlib import Path


def number(path):
    try:
        value = int(path.read_text().strip())
        return value if 0 <= value < 2**60 else None
    except (OSError, ValueError):
        return None


def sample(root=Path("/sys/fs/cgroup")):
    v2 = (root / "cgroup.controllers").exists()
    if not v2:
        root = root / "memory"
    events = root / ("memory.events" if v2 else "memory.oom_control")
    try:
        kills = int(dict(line.split() for line in events.read_text().splitlines())["oom_kill"])
    except (OSError, KeyError, ValueError):
        kills = None
    peak = number(root / ("memory.peak" if v2 else "memory.max_usage_in_bytes"))
    limit = number(root / ("memory.max" if v2 else "memory.limit_in_bytes"))
    current = number(root / ("memory.current" if v2 else "memory.usage_in_bytes"))
    return dict(peak=peak, limit=limit, kills=kills, current=current)


def mib(n):
    return "unavailable" if n is None else f"{n / 1048576:,.1f} MiB"


def summary(stats):
    peak, limit, kills = (stats[k] for k in ("peak", "limit", "kills"))
    percent = f" ({100 * peak / limit:.1f}%)" if peak is not None and limit else ""
    return (f"Peak memory: {mib(peak)} / {mib(limit)}{percent} · "
            f"OOM kills: {kills if kills is not None else 'unavailable'}")


if __name__ == "__main__":
    stats = sample()
    line = summary(stats)
    print(line)
    if stats["kills"]:
        print("::warning::" + line)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as output:
            print("### VPS worker memory\n\n" + line +
                  "\n\nIncludes the runner, job processes and memory-backed files.", file=output)
