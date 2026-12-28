"""Keep the private controller socket in the supervisor, outside the job."""
import json
import os
import socket
import subprocess
import sys
import time

sys.path.insert(0, "/opt")
from memory_stats import sample


def run(client, config):
    # Close all extra descriptors before executing repository-controlled code.
    proc = subprocess.Popen([
        "timeout", "-k", "15", "2400", "setpriv", "--reuid=1000",
        "--regid=1000", "--clear-groups", "--no-new-privs", "/opt/listen"
    ], stdin=subprocess.PIPE, close_fds=True, env=dict(os.environ, HOME="/home/node",
        USER="node", ACTIONS_RUNNER_HOOK_JOB_COMPLETED="/opt/report.sh"))
    with proc.stdin:
        proc.stdin.write(config)
    client.settimeout(1)
    high = None
    while True:
        try:
            status = proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            status = None
        stats = sample()
        if stats["current"] is not None:
            high = max(high or 0, stats["current"])
        stats.update(sampled=high, done=status is not None, exit=status)
        try:
            client.sendall(json.dumps(stats).encode() + b"\n")
        except OSError:
            # A reporting outage must not stop a running job.
            return proc.wait()
        if status is not None:
            return status


if __name__ == "__main__":
    while True:
        with socket.socket(socket.AF_UNIX) as client:
            try:
                client.settimeout(150)
                client.connect("/jit/enroll")
                config = client.makefile("rb").readline(262144)
            except OSError:
                config = b""
            if config.strip() and config.endswith(b"\n"):
                sys.exit(run(client, config))
        time.sleep(45)
