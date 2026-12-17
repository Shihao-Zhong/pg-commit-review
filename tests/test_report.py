"""Tests for pick.py and report.py. Run with: python3 tests/test_report.py <postgres clone>"""
import json, os, subprocess, sys, tempfile
here = os.path.dirname(os.path.abspath(__file__))
pg = sys.argv[1]
run = lambda *a: subprocess.run([sys.executable, *a], capture_output=True, text=True)
git = lambda *a: subprocess.run(["git", "-C", pg, *a], check=True, capture_output=True, text=True).stdout.strip()
tmp = tempfile.mkdtemp()
out = os.path.join(tmp, "pick.json")
pick = lambda *a: (run(f"{here}/../scripts/pick.py", "--repo", pg, "--out", out, *a), json.load(open(out)) if os.path.exists(out) else None)

# Walking in steps of 3 must visit every commit once, in order, and reach the tip.
tip = git("rev-parse", "9fa4febedde3"); start = git("rev-parse", "9fa4febedde3~25")
want = git("rev-list", "--reverse", f"{start}..{tip}").split()
state, seen = os.path.join(tmp, "state"), []
open(state, "w").write(start)
for _ in range(50):
    r, p = pick("--branch", tip, "--state", state, "--max", "3")
    assert r.returncode == 0, r.stderr
    assert len(p["review"]) <= 3
    got = {c["sha"] for c in p["review"] + p["skipped"]}
    step = [s for s in want if s in got]
    assert len(step) == len(got) and step == want[len(seen):len(seen) + len(step)]
    seen += step
    open(state, "w").write(p["next_sha"])
    if not p["left"]:
        break
assert seen == want, "a commit was lost"
assert pick("--branch", tip, "--state", state)[1]["review"] == []
assert pick("--commits", "$(id)")[0].returncode != 0
assert pick("--branch", start, "--state", state)[0].returncode != 0, "state ahead of the branch must be an error"

# One commit of each kind of outcome.
c = [dict(sha=ch * 40, short=ch * 11, subject=f"Commit {ch} <b> @someone", tier="deep") for ch in "abcdef"]
json.dump(dict(review=c, skipped=[], left=2, next_sha="f" * 40), open(out, "w"))
res = os.path.join(tmp, "res")
def put(ch, files):
    for name, data in files.items():
        p = os.path.join(res, ch * 40, name); os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(data if isinstance(data, str) else json.dumps(data))
done = {"status.json": {"finished": True}}
f = lambda v, s, rr=True: {"findings/1/finding.json": {"title": "T-" + v + " cc @tgl #123"}, "findings/1/check.sh": "exit 1",
                        "findings/1/verdict.json": {"verdict": v}, "findings/1/refute.json": {"stands": s, "reran": rr, "reason": "r"}}
put("a", {**done, **f("caused_here", True)})
put("b", {**done, **f("caused_here", False), "outcomes.json": [
    {"title": "IDEA-untested", "outcome": "not_tested", "reason": "no locale"},
    {"title": "IDEA-odd", "outcome": "maybe", "reason": "x"},
    {"title": "IDEA-done", "outcome": "disproved", "reason": "ran it"}]})
put("c", {**done, **f("not_shown", True)})       # the refuter cannot rescue an unproven finding
put("d", {**done, **f("caused_here", True, False)})  # nobody re-ran it
small = f("older_bug", True); small["findings/1/refute.json"]["severity"] = "low"
for name, data in small.items():
    put("a", {name.replace("/1/", "/2/"): data})
put("e", f("caused_here", True) and {"summary.md": "x"})  # job died
# f has no results at all
md = os.path.join(tmp, "r.md")
r = run(f"{here}/../scripts/report.py", out, res, md); text = open(md).read()
assert r.stdout.splitlines() == ["1 finding in 6 commits, 1 small, 2 not reviewed", "issue yes", "next " + "f" * 40], r.stdout
assert text.count("\n## T-") + text.startswith("## T-") == 1
part = text.split("## Real but small")[1].split("\n## ")[0]
assert "T-older_bug" in part and "T-caused_here" not in part
failed = text.split("## Not reviewed")[1].split("##")[0]
assert "eeee" in failed and "ffff" in failed and "aaaa" not in failed
clean = text.split("## Reviewed, nothing proven")[1]
assert "1 rejected" in clean and clean.count("1 could not be shown") == 2 and "ffff" not in clean
assert "2 not tested" in clean
overruled = text.split("## Shown by a test, rejected")[1].split("\n## ")[0]
assert "bbbb" in overruled and "T-caused_here" in overruled and "aaaa" not in overruled and "cccc" not in overruled
assert "IDEA-untested" in text and "IDEA-odd" in text and "IDEA-done" not in text
assert "@tgl" not in text and "@someone" not in text and "#123" not in text
put("a", {"findings/1/check.sh": "exit 1 # SCRIPT\n" * 900})
for i in range(10, 22):
    for name, data in f("caused_here", True).items():
        put("a", {name.replace("/1/", f"/{i}/"): data if "check" not in name else "exit 1 # SCRIPT\n" * 900})
run(f"{here}/../scripts/report.py", out, res, md); text = open(md).read()
assert len(text) < 65536 and "SCRIPT" not in text and "IDEA-untested" in text, "long reports drop the scripts, not the text"
r = run(f"{here}/../scripts/report.py", out, os.path.join(tmp, "nothing"), md)
assert r.stdout.splitlines()[1:] == ["issue yes", "next "], "do not move when every review failed"
# A clean day opens no issue.
def day(name, commits, done, run_json):
    for x in commits: x["parent"] = "parent of " + x["short"]
    json.dump(dict(review=commits, skipped=[], left=0, next_sha="f" * 40), open(out, "w"))
    for x in done:
        os.makedirs(os.path.join(tmp, name, x["sha"]))
        json.dump({"finished": True}, open(os.path.join(tmp, name, x["sha"], "status.json"), "w"))
    os.makedirs(os.path.join(tmp, name), exist_ok=True)
    json.dump(run_json, open(os.path.join(tmp, name, "run.json"), "w"))
    return run(f"{here}/../scripts/report.py", out, os.path.join(tmp, name), md).stdout.splitlines(), open(md).read()
cost = {x["sha"]: {"cost": 1.5} for x in c}
got, text = day("quiet", c[:1], c[:1], dict(again=[], stopped="", commits={c[0]["sha"]: cost[c[0]["sha"]]}, minutes=7))
assert got == ["0 findings in 1 commit", "issue no", "next " + "f" * 40], got
assert "7 minutes and 1.50 USD" in text
# No time for the last two. They wait, and the next run starts right before them.
got, text = day("late", c[:4], c[:2], dict(again=[x["sha"] for x in c[2:4]], stopped="", commits={}))
assert got == ["0 findings in 2 commits", "issue no", "next parent of " + c[2]["short"]], got
assert "2 newer commits wait" in text and "Not reviewed" not in text
# The plan's limit was hit before anything was done. That is not a clean day.
got, text = day("limit", c[:3], [], dict(again=[x["sha"] for x in c[:3]], stopped="You've hit your limit", commits={}))
assert got == ["0 findings in 0 commits, stopped early", "issue yes", "next parent of " + c[0]["short"]], got
assert "hit your limit" in text and "No proven problem" not in text
assert "./setup" not in text, text
got, text = day("token", c[:3], [], dict(again=[x["sha"] for x in c[:3]], stopped="Failed to authenticate. API Error: 401", commits={}))
assert "Run `./setup` again" in text, text
print("ok")
