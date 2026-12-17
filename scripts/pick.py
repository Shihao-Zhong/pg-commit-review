#!/usr/bin/env python3
"""Choose which new upstream commits to review.

  pick.py --repo PG --state state/last-sha --max 5 --out pick.json
  pick.py --repo PG --commits "sha1 sha2"  --out pick.json     # manual run

Writes pick.json:
  review    commits to review now, oldest first, each with a tier
  skipped   commits that change no code, with the reason
  next_sha  where the next scheduled run starts (empty for a manual run)
  left      commits that did not fit under --max and wait for the next run

A commit is never dropped silently: it is in review, in skipped, or counted
in left.
"""
import argparse
import json
import re
import subprocess
import sys

# Subjects of commits that are mechanical by nature.
MECHANICAL = re.compile(
    r"^(Translation updates|Stamp |Run pgindent|pgindent|Update copyright|"
    r"Add .* to \.git-blame-ignore-revs|Release notes|Last-minute updates for release notes)",
    re.I,
)

# Places where a small change can lose data, hang, or give wrong answers.
SENSITIVE = re.compile(
    r"^src/backend/(access/(transam|heap|nbtree|hash|gin|gist|spgist|brin|common|index|table)"
    r"|storage|replication|postmaster|catalog|executor|optimizer|utils/(cache|time|sort|activity))/"
    r"|^src/bin/(pg_dump|pg_upgrade|pg_rewind|pg_basebackup|pg_combinebackup|pg_resetwal)/"
    r"|^src/include/(access|storage|replication)/"
)

CODE = re.compile(r"\.(c|h|y|l|cpp|pl|pm|py|sql|dat|in|control)$")
TEST = re.compile(r"(^|/)(test|tests|t|expected|specs|sql|isolation|regress|modules)/")


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], check=True, capture_output=True, text=True
    ).stdout


def is_code(path):
    if path.startswith(("doc/", "src/tools/", ".github/")):
        return False
    # contrib extension scripts live in contrib/<name>/*.sql, tests in .../sql/
    return bool(CODE.search(path)) and not TEST.search(path)


def classify(repo, sha, deep_lines, sensitive_lines):
    subject = git(repo, "show", "-s", "--format=%s", sha).strip()
    lines = 0
    sensitive = False
    for row in git(repo, "show", "--format=", "--numstat", "--no-renames", sha).splitlines():
        added, removed, path = row.split("\t", 2)
        if not is_code(path) or added == "-":
            continue
        lines += int(added) + int(removed)
        sensitive = sensitive or bool(SENSITIVE.search(path))
    info = {"sha": sha, "short": sha[:11], "subject": subject, "lines": lines}
    if MECHANICAL.search(subject):
        return dict(info, tier="skip", why="mechanical commit")
    if lines == 0:
        return dict(info, tier="skip", why="no code outside docs and tests")
    if lines >= deep_lines:
        return dict(info, tier="deep", why=f"{lines} lines of code")
    if sensitive and lines >= sensitive_lines:
        return dict(info, tier="deep", why=f"{lines} lines in a sensitive area")
    return dict(info, tier="quick", why=f"{lines} lines of code")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--branch", default="origin/master")
    ap.add_argument("--state")
    ap.add_argument("--commits", default="")
    ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--deep-lines", type=int, default=200)
    ap.add_argument("--sensitive-lines", type=int, default=50)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    wanted = a.commits.replace(",", " ").split()
    for w in wanted:
        if not re.fullmatch(r"[0-9a-f]{7,40}", w):
            sys.exit(f"not a commit id: {w!r}")

    if wanted:
        shas = [git(a.repo, "rev-parse", "--verify", w + "^{commit}").strip() for w in wanted]
        # Oldest first, so that neighbors can share their builds.
        shas = git(a.repo, "rev-list", "--no-walk=sorted", "--reverse", *shas).split()
        last = ""
    else:
        tip = git(a.repo, "rev-parse", a.branch).strip()
        try:
            last = open(a.state).read().strip()
        except FileNotFoundError:
            last = ""
        if last:
            if subprocess.run(["git", "-C", a.repo, "merge-base", "--is-ancestor", last, tip]).returncode:
                sys.exit(f"{last} in {a.state} is not an ancestor of {a.branch}")
            shas = git(a.repo, "rev-list", "--reverse", f"{last}..{tip}").split()
        else:
            # First run: look at the newest commit only, do not walk all history.
            shas = [tip]

    review, skipped, next_sha, left = [], [], last, 0
    for i, sha in enumerate(shas):
        c = classify(a.repo, sha, a.deep_lines, a.sensitive_lines)
        if wanted and c["tier"] == "skip":
            c = dict(c, tier="quick", why="asked for by hand")
        if c["tier"] == "skip":
            skipped.append(c)
        elif not wanted and len(review) >= a.max:
            left = len(shas) - i
            break
        else:
            c["parent"] = git(a.repo, "rev-parse", sha + "^").strip()
            review.append(c)
        next_sha = sha

    out = {
        "review": review,
        "skipped": skipped,
        "left": left,
        "next_sha": "" if wanted else next_sha,
    }
    with open(a.out, "w") as f:
        json.dump(out, f, indent=1)
    print(f"review {len(review)}, skipped {len(skipped)}, left {left}, next {next_sha[:11] or '-'}")


if __name__ == "__main__":
    main()
