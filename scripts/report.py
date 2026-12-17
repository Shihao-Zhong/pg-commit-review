#!/usr/bin/env python3
"""Turn the results of one run into a Markdown report.

  report.py <pick.json> <results dir> <out.md>

<results dir> has one directory per reviewed commit, named by its full id, and
run.json, which lists the commits that nobody got to. A commit whose review did
not finish is reported as unfinished. It is never reported as clean.

Prints three lines:
  the issue title
  "issue yes", or "issue no" when there is nothing to look at
  "next <sha>", the last commit that needs no more work. It stays before the
  first commit that nobody got to, and does not move when every review failed.
"""
import json
import os
import re
import sys

PROVEN = {"caused_here", "new_code", "older_bug"}
MEANING = {
    "caused_here": "The parent commit behaves correctly and this one does not.",
    "new_code": "The feature is new in this commit, so there is no earlier behavior to compare.",
    "older_bug": "The parent commit has the same problem, so this commit did not cause it.",
}


def safe(text, limit=2000):
    """Model text goes into an issue. Keep it from pinging people or linking."""
    text = str(text)[:limit]
    text = re.sub(r"@(?=\w)", "@​", text)
    text = re.sub(r"#(?=\d)", "#​", text)
    return text.replace("<", "&lt;").replace("```", "'''")


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def link(c):
    return f"[{c['short']}](https://git.postgresql.org/cgit/postgresql.git/commit/?id={c['sha']}) {safe(c['subject'])}"


def read_commit(c, root):
    d = os.path.join(root, c["sha"])
    status = load(os.path.join(d, "status.json")) or {}
    stands, rejected, unproven = [], [], []
    base = os.path.join(d, "findings")
    for n in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        f = os.path.join(base, n)
        info = load(os.path.join(f, "finding.json")) or {"title": f"finding {n} has no readable finding.json"}
        verdict = (load(os.path.join(f, "verdict.json")) or {}).get("verdict", "not_run")
        refute = load(os.path.join(f, "refute.json")) or {}
        item = dict(info=info, verdict=verdict, refute=refute, dir=f)
        if verdict not in PROVEN:
            unproven.append(item)
        elif refute.get("stands") is True and refute.get("reran") is True:
            stands.append(item)
        elif refute.get("stands") is False:
            rejected.append(item)
        else:
            item["verdict"] = "not_rechecked"
            unproven.append(item)
    finished = status.get("finished") is True
    outcomes = load(os.path.join(d, "outcomes.json"))
    outcomes = [o for o in outcomes if isinstance(o, dict)] if isinstance(outcomes, list) else []
    untested = [o for o in outcomes if o.get("outcome") not in ("shown", "disproved")]
    return dict(c, finished=finished, why=status.get("why", ""), stands=stands, rejected=rejected, unproven=unproven, untested=untested)


def is_small(x):
    return x["refute"].get("severity") == "low"


def write(pick, rows, run, scripts):
    good = [r for r in rows if r["stands"]]
    unfinished = [r for r in rows if not r["finished"]]
    clean = [r for r in rows if r["finished"] and not r["stands"]]
    big = [(r, x) for r in good for x in r["stands"] if not is_small(x)]
    big.sort(key=lambda rx: rx[1]["refute"].get("severity") != "high")
    small = [(r, x) for r in good for x in r["stands"] if is_small(x)]

    w = []
    if run.get("stopped"):
        w += ["## Stopped early", "", f"The model could not be used any more: {safe(run['stopped'], 300)}", ""]
        if re.search("authenticat|401", run["stopped"], re.I):
            w += ["Run `./setup` again to put in a new token.", ""]
    if unfinished:
        w += ["## Not reviewed, the job failed", ""]
        w += [f"- {link(r)}" + (f" ({safe(r['why'], 300)})" if r["why"] else "") for r in unfinished] + [""]
    for r, x in big:
        i = x["info"]
        w += [
            f"## {safe(i.get('title', 'untitled'), 200)}",
            "",
            f"Commit: {link(r)}",
            f"Where: {safe(i.get('where', '?'), 200)}",
            f"Kind: {safe(i.get('severity', '?'), 40)}, severity {safe(x['refute'].get('severity', '?'), 10)}",
            f"Test: {MEANING[x['verdict']]}",
            "",
            safe(i.get("explanation", "")),
            "",
            f"**Correct behavior.** {safe(i.get('correct_behavior', ''))}",
            "",
            f"**Who hits it.** {safe(i.get('who_hits_it', ''))}",
            "",
            f"**Second look.** {safe(x['refute'].get('reason', ''))}",
            "",
        ]
        if not scripts:
            w += [f"The test is in the artifacts of this run, findings/{os.path.basename(x['dir'])}/check.sh.", ""]
            continue
        try:
            with open(os.path.join(x["dir"], "check.sh"), encoding="utf-8", errors="replace") as f:
                script = f.read(12000).replace("```", "'''")
            w += ["<details><summary>check.sh</summary>", "", "```bash", script, "```", "</details>", ""]
        except OSError:
            pass
    if rows and not good:
        w += ["No proven problem in this run.", ""]
    if small:
        w += ["## Real but small", "", "Each one has a failing test, in the artifacts of this run.", ""]
        for r, x in small:
            old = "older" if x["verdict"] == "older_bug" else "new"
            w += [f"<details><summary>{r['short']} ({old}): {safe(x['info'].get('title', '?'), 300)}</summary>", "",
                  safe(x["info"].get("explanation", ""), 900), "", safe(x["refute"].get("reason", ""), 600), "", "</details>", ""]
    if clean:
        w += ["## Reviewed, nothing proven", ""]
        for r in clean:
            note = []
            if r["rejected"]:
                note.append(f"{len(r['rejected'])} rejected on the second look")
            if r["unproven"]:
                note.append(f"{len(r['unproven'])} could not be shown")
            if r["untested"]:
                note.append(f"{len(r['untested'])} not tested, see below")
            w.append(f"- {link(r)}" + (f" ({', '.join(note)})" if note else ""))
        w.append("")
    rejected = [(r, x) for r in rows for x in r["rejected"]]
    if rejected:
        w += ["## Shown by a test, rejected on the second look", ""]
        w += ["The test really fails. The second look argued that this is not a bug, and it can be wrong.", ""]
        for r, x in rejected:
            w.append(f"- {r['short']}: {safe(x['info'].get('title', '?'), 300)}")
            w.append(f"  Rejected because: {safe(x['refute'].get('reason', 'no reason given'), 900)}")
        w.append("")
    untested = [(r, o) for r in rows for o in r["untested"]]
    if untested:
        w += ["## Ideas nobody has tested", "", "These are guesses from reading the code.", ""]
        for r, o in untested:
            w.append(f"- {r['short']}: {safe(o.get('title', '?'), 300)} ({safe(o.get('reason', 'no reason given'), 500)})")
        w.append("")
    if pick["skipped"]:
        w += ["<details><summary>Skipped, no code to review</summary>", ""]
        w += [f"- {link(c)}" for c in pick["skipped"]] + ["", "</details>", ""]
    if pick["left"]:
        w += [f"{pick['left']} newer commit{'s wait' if pick['left'] != 1 else ' waits'} for the next run.", ""]
    if run.get("commits"):
        cost = sum(c["cost"] for c in run["commits"].values())
        w += [f"This run took {run.get('minutes', '?')} minutes and {cost:.2f} USD at API prices.", ""]
    w += ["An LLM wrote these findings and a script ran the tests. A person should read them before anything is sent."]

    return "\n".join(w) + "\n"


def main():
    pick = load(sys.argv[1])
    if pick is None:
        sys.exit("cannot read pick.json")
    run = load(os.path.join(sys.argv[2], "run.json")) or {}
    again = set(run.get("again", []))
    if pick["next_sha"]:
        # These come back in the next run, so this report leaves them out.
        waiting = [c for c in pick["review"] if c["sha"] in again]
        pick["review"] = [c for c in pick["review"] if c["sha"] not in again]
        pick["left"] += len(waiting)
        if waiting:
            pick["next_sha"] = waiting[0]["parent"]
    rows = [read_commit(c, sys.argv[2]) for c in pick["review"]]
    # GitHub takes at most 65536 characters. Drop the scripts before the text.
    text = write(pick, rows, run, True)
    if len(text) > 64000:
        text = write(pick, rows, run, False)[:64000]
    with open(sys.argv[3], "w", encoding="utf-8") as f:
        f.write(text)

    found = [x for r in rows for x in r["stands"]]
    small = sum(map(is_small, found))
    count, unfinished = len(found) - small, sum(not r["finished"] for r in rows)
    title = f"{count} finding{'s' if count != 1 else ''} in {len(rows)} commit{'s' if len(rows) != 1 else ''}"
    if small:
        title += f", {small} small"
    if unfinished:
        title += f", {unfinished} not reviewed"
    if run.get("stopped"):
        title += ", stopped early"
    print(title)
    look = found or unfinished or run.get("stopped") or any(r["rejected"] or r["unproven"] for r in rows)
    print("issue", "yes" if look else "no")
    print("next", "" if rows and unfinished == len(rows) else pick["next_sha"])


if __name__ == "__main__":
    main()
