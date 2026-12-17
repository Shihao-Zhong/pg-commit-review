"""Tests for review.py with a stand-in for docker. Run with: python3 tests/test_review.py <postgres clone>"""
import json, os, stat, subprocess, sys, tempfile
here = os.path.dirname(os.path.abspath(__file__))
pg = os.path.abspath(sys.argv[1])
git = lambda *a: subprocess.run(["git", "-C", pg, *a], check=True, capture_output=True, text=True).stdout.strip()

# Plays the build, the model and the judge. $MODE picks what goes wrong.
DOCKER = r'''#!/usr/bin/env python3
import glob, json, os, random, sys, time
a = sys.argv[1:]
top, mode = os.environ["TOP"], os.environ["MODE"]
if a[0] == "kill":
    try:
        os.kill(int(open(f"{top}/pid-{a[1]}").read()), 9)
    except OSError:
        pass
    sys.exit()
name = a[a.index("--name") + 1]
open(f"{top}/pid-{name}", "w").write(str(os.getpid()))
log = lambda s: open(top + "/events", "a").write(s + "\n")
time.sleep(random.random() / 20)
if name.startswith("pcr-build-"):
    if mode == "nobuild" and name.endswith(os.environ["BAD"][:11]):
        sys.exit(1)
    os.makedirs(f"{top}/inst/{a[-1]}/bin")
    log(f"installs {len(os.listdir(top + '/inst'))}")
    sys.exit()
work = a[a.index("-w") + 1]
step, short = name.split("-")[1:]
if mode == "hang" and "BACKGROUND_TASKS=1" not in " ".join(a):
    sys.exit(9)
def end(text="done", error=False):
    print(json.dumps({"type": "result", "subtype": "success", "is_error": error, "result": text, "total_cost_usd": 1}))
    if mode == "hang" and step == "prove":
        sys.stdout.flush()
        os.utime(1, (time.time() - 100, time.time() - 100))
        time.sleep(1000)
    sys.exit(error)
if step != "judge" and "Read" not in sys.stdin.read() + "Read":
    sys.exit(9)
if step != "read":
    for b in ("parent", "commit"):
        assert os.path.isdir(f"{work}/inst/{b}/bin"), "a build is gone"
if mode == "limit" and short == os.environ["BAD"][:11]:
    end("You've hit your limit · resets 3pm", True)
if step == "read":
    open(work + "/out/worksheet.md", "w").write("x")
    if not (mode == "noanswer" and short == os.environ["BAD"][:11]):
        json.dump([{"title": "idea"}], open(work + "/out/suspicions.json", "w"))
    print(json.dumps({"type": "user", "text": "the token is sk-ant-" + "y" * 40}))
elif step == "prove":
    os.makedirs(work + "/out/findings/1")
    open(work + "/out/findings/1/check.sh", "w").write("exit 1")
    if mode == "slow":
        sys.stdout.flush()
        time.sleep(1000)
    open(work + "/out/summary.md", "w").write("first")
    json.dump([{"title": "idea", "outcome": "shown"}], open(work + "/out/outcomes.json", "w"))
elif step == "judge":
    json.dump({"verdict": "caused_here"}, open(work + "/out/findings/1/verdict.json", "w"))
elif step == "refute":
    json.dump({"stands": True, "reran": True}, open(work + "/out/findings/1/refute.json", "w"))
    open(work + "/out/summary.md", "w").write("changed later")
end()
'''

def go(mode, count, start_for="180", bad=None):
    top = tempfile.mkdtemp()
    os.symlink(os.path.abspath(os.path.join(pg, git("rev-parse", "--git-common-dir"))), top + "/git")
    shas = git("rev-list", "--reverse", f"9fa4febedde3~{count}..9fa4febedde3").split()
    commits = [dict(sha=s, short=s[:11], parent=git("rev-parse", s + "^"), tier="quick") for s in shas]
    json.dump(dict(review=commits), open(top + "/pick.json", "w"))
    os.makedirs(top + "/bin")
    with open(top + "/bin/docker", "w") as f:
        f.write(DOCKER)
    os.chmod(top + "/bin/docker", stat.S_IRWXU)
    if mode == "slow":
        os.environ["PROVE_MINUTES"] = "0.1"
    env = dict(os.environ, CLAUDE_CODE_OAUTH_TOKEN="x", PATH=top + "/bin:" + os.environ["PATH"], TOP=top, MODE=mode, BAD=shas[bad or 0])
    r = subprocess.run([sys.executable, here + "/../scripts/review.py", "--top", top, "--pick", top + "/pick.json",
                        "--start-for", start_for], env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    status = {}
    for i, s in enumerate(shas):
        try:
            status[i] = json.load(open(f"{top}/results/{s}/status.json"))
        except OSError:
            pass
    return top, shas, json.load(open(top + "/results/run.json")), status, r.stdout

# Every commit is reviewed, and the disk does not fill up on the way.
top, shas, run, status, out = go("fine", 30)
assert not run["again"] and len(run["commits"]) == 30 and all(s["finished"] for s in status.values()), out
assert max(int(l.split()[1]) for l in open(top + "/events")) <= 12
assert os.listdir(top + "/inst") == [] and os.listdir(top + "/c") == []
one = f"{top}/results/{shas[7]}"
assert open(one + "/summary.md").read() == "first", "the second look must not change the results"
assert json.load(open(one + "/findings/1/refute.json"))["stands"] and os.path.exists(one + "/prove.log.json")
assert subprocess.run(["grep", "-rl", "sk-ant-y", top + "/results"], capture_output=True).returncode == 1
assert run["commits"][shas[7]]["cost"] == 3

# One bad commit does not stop the others, and never looks clean.
top, shas, run, status, out = go("noanswer", 6, bad=2)
assert [i for i, s in status.items() if not s["finished"]] == [2] and "suspicions.json" in status[2]["why"]
# A version that does not build spoils itself and the commit after it.
top, shas, run, status, out = go("nobuild", 6, bad=2)
assert [i for i, s in status.items() if not s["finished"]] == [2, 3] and "did not build" in status[3]["why"]
# The plan's limit: start nothing new, and keep the rest for the next run.
top, shas, run, status, out = go("limit", 20, bad=4)
assert "hit your limit" in run["stopped"] and shas[4] in run["again"] and set(shas[8:]) <= set(run["again"]), run
assert len(run["again"]) + len(run["commits"]) == 20
# The model answers, but something it started keeps the command alive.
top, shas, run, status, out = go("hang", 2)
assert all(s["finished"] for s in status.values()) and len(status) == 2, out
# The time for one step runs out. What was written by then is judged and kept.
top, shas, run, status, out = go("slow", 1)
assert status[0]["finished"] and json.load(open(f"{top}/results/{shas[0]}/findings/1/refute.json"))["stands"], out
left = json.load(open(f"{top}/results/{shas[0]}/outcomes.json"))
assert [o["outcome"] for o in left] == ["not_tested"] and "stopped after" in left[0]["reason"], left
# No time at all.
top, shas, run, status, out = go("fine", 3, start_for="-1")
assert run["again"] == shas and not run["stopped"] and not status
print("ok")
