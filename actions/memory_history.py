"""Small owner-only history, separate from the job and its temporary filesystem."""
import html
import json
from pathlib import Path
import time
from memory_stats import mib, summary

FILE = Path("memory-history.json")


def records():
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return []


def save(rows):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows[:100]))
    tmp.replace(FILE)


def monitor(stream, job):
    rows = records()
    row = dict(job, when=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), state="Running")
    rows.insert(0, row)
    last = None
    try:
        while line := stream.readline(1024):
            data = json.loads(line)
            row.update({k:data[k] for k in ("peak", "limit", "kills", "sampled")})
            if data["done"]:
                row["state"] = "Recorded" if data["exit"] == 0 else "Runner stopped"
                break
            key = (row["peak"], row["kills"], row["sampled"] if row["peak"] is None else None)
            if key != last:
                save(rows)
                last = key
    finally:
        if row["state"] == "Running":
            row["state"] = "Interrupted · last sample"
        save(rows)


def page():
    parts = ['<h2>Worker memory</h2><p>Last 100 worker sessions, including job processes '
             'and memory-backed files. OOM kills count processes killed by Linux for '
             'lack of memory. Open a run for its test result.</p>']
    for r in records():
        repo = html.escape(r["repo"])
        link = f'https://github.com/{repo}/actions/runs/{r["run"]}/attempts/{r["attempt"]}'
        text = summary(r) if "peak" in r else "No sample available"
        if r.get("peak") is None and r.get("sampled") is not None:
            text += " · Highest sample: " + mib(r["sampled"])
        parts.append(f'<hr><p><strong><a href="{link}">{repo} · #{r["number"]} '
                     f'· attempt {r["attempt"]}</a></strong><br>{r["when"]} · {r["state"]}'
                     f'<br>{text}</p>')
    if len(parts) == 1:
        parts.append("<p>No builds recorded yet.</p>")
    return "".join(parts)
