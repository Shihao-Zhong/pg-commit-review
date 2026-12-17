#!/usr/bin/env python3
"""Stop the daily run before this repository uses up the month's free minutes.

  minutes.py <owner/repo> <limit>

Adds up the job times of this month's runs, each rounded up to a full minute as
GitHub bills them. Exits 1 when less than an hour is left. Otherwise it writes
start_for, the minutes in which the run may start new commits, to $GITHUB_OUTPUT.
It cannot see other repositories.
"""
import datetime
import json
import math
import os
import subprocess
import sys


def api(path, key):
    out = subprocess.run(["gh", "api", "--paginate", path, "--jq", f".{key}[]"],
                         check=True, capture_output=True, text=True).stdout
    return [json.loads(line) for line in out.splitlines()]


def job_minutes(job):
    if not job.get("started_at") or not job.get("completed_at") or job.get("conclusion") == "skipped":
        return 0
    at = [datetime.datetime.fromisoformat(job[k].replace("Z", "+00:00")) for k in ("started_at", "completed_at")]
    return max(0, math.ceil((at[1] - at[0]).total_seconds() / 60))


def main():
    repo, limit = sys.argv[1], int(sys.argv[2])
    first = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-01")
    runs = api(f"repos/{repo}/actions/runs?per_page=100&created=%3E%3D{first}", "workflow_runs")
    used = sum(job_minutes(j) for r in runs for j in api(f"repos/{repo}/actions/runs/{r['id']}/jobs?per_page=100&filter=all", "jobs"))
    print(f"{used} of {limit} minutes used since {first}, {len(runs)} runs")
    if limit - used < 60:
        print("::error::This month's minutes are used up, so nothing was reviewed. The next run carries on from the same commit.")
        sys.exit(1)
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
        f.write(f"start_for={min(180, limit - used - 45)}\n")


if __name__ == "__main__":
    main()
