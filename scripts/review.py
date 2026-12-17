#!/usr/bin/env python3
"""Review all picked commits on one machine.

  review.py --top <dir> --pick <pick.json> [--parallel 3] [--start-for 180] [--thread]

One thread builds the commits in order. Neighbors share their build, because the
parent of one commit is usually the commit before it. The other threads take one
commit each and go through read, prove, judge and second look.

Every step runs in a container of its own that sees only the files of its commit
and the two builds, which it cannot change. The judge has no network and runs in
a fresh container, so nothing the model left running can disturb it.

<top>/git is a bare clone of PostgreSQL. Results go to <top>/results/<sha>/, and
<top>/results/run.json lists the commits that still have to be reviewed. It is
written before the first commit, so a run that is cut off loses nothing.

Needs CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY in the environment, and the
image "pcr".
"""
import argparse
import collections
import concurrent.futures
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROVEN = {"caused_here", "new_code", "older_bug"}
IMAGE = os.environ.get("PCR_IMAGE", "pcr")
MODEL = os.environ.get("REVIEW_MODEL", "claude-opus-5-5")
# step: most turns, most minutes
LIMITS = {"read": (120, 45), "prove": (250, float(os.environ.get("PROVE_MINUTES", 45))), "refute": (120, 40)}
SECRET = re.compile(r"(sk-ant-|gh[opsur]_|github_pat_)[A-Za-z0-9_-]{20,}")


class Failed(Exception):
    """This commit could not be reviewed. The report says so."""


class OutOfTime(Failed):
    """The step used up its minutes. What it wrote so far is still good."""


class OutOfService(Exception):
    """The model cannot be used any more, for example the plan's limit is hit."""


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save(path, data):
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(path + ".new", path)


def say(short, text):
    print(f"{time.strftime('%H:%M:%S')} {short} {text}", flush=True)


def docker(name, minutes, rw, ro, command, cwd=None, env=(), network=True, stdout=None, stdin=None, over=None):
    """Run one command in the image. Every path is the same inside and outside.

    over() says when the work is done although the command has not ended yet.
    """
    args = ["docker", "run", "--rm", "--init", "-i", "--name", name, "--shm-size=1g"]
    if not network:
        args += ["--network", "none"]
    for p in rw:
        args += ["-v", f"{p}:{p}"]
    for p in ro:
        args += ["-v", f"{p}:{p}:ro"]
    for e in env:
        args += ["-e", e]
    if cwd:
        args += ["-w", cwd]
    run = subprocess.Popen(args + [IMAGE] + command, stdin=stdin or subprocess.DEVNULL,
                           stdout=stdout, stderr=subprocess.STDOUT)
    began = time.time()
    while True:
        try:
            return run.wait(timeout=10)
        except subprocess.TimeoutExpired:
            done = over and over()
            if not done and time.time() - began < minutes * 60:
                continue
        subprocess.run(["docker", "kill", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        run.wait()
        return 0 if done else 124


class Builder(threading.Thread):
    """Builds every version that is needed, in the order the reviews need them.

    An install is deleted after its last review. The builder waits when it is far
    ahead, because forty installs do not fit on the disk.
    """

    def __init__(self, top, commits, ahead):
        super().__init__(daemon=True)
        self.top, self.room = top, threading.Semaphore(ahead)
        self.users = collections.Counter(s for c in commits for s in {c["parent"], c["sha"]})
        shas = self.shas = list(dict.fromkeys(s for c in commits for s in (c["parent"], c["sha"])))
        self.lock = threading.Lock()
        self.done = {s: threading.Event() for s in shas}
        self.ok, self.now, self.stopped = {}, "", False

    def run(self):
        for sha in self.shas:
            self.room.acquire()
            try:
                if self.stopped or not self.users[sha]:
                    continue
                began, self.now = time.time(), f"pcr-build-{sha[:11]}"
                code = docker(self.now, 60,
                              [f"{self.top}/build", f"{self.top}/inst", f"{self.top}/ccache"],
                              [f"{self.top}/git", HERE], ["bash", f"{HERE}/build.sh", self.top, sha], network=False)
                self.ok[sha] = code == 0
                say(sha[:11], f"build {'done' if code == 0 else 'FAILED'} in {time.time() - began:.0f}s")
            finally:
                self.done[sha].set()

    def release(self, commit):
        """The review of this commit is over."""
        for sha in {commit["parent"], commit["sha"]}:
            with self.lock:
                self.users[sha] -= 1
                last = not self.users[sha]
            if last:
                self.room.release()
                # A build that is still running or still to come is left alone.
                if self.done[sha].is_set():
                    shutil.rmtree(f"{self.top}/inst/{sha}", ignore_errors=True)

    def stop(self):
        self.stopped = True
        self.room.release()
        if self.is_alive():
            subprocess.run(["docker", "kill", self.now], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def need(self, sha):
        self.done[sha].wait()
        if not self.ok.get(sha):
            raise Failed(f"{sha[:11]} did not build")
        return f"{self.top}/inst/{sha}"


class Review:
    def __init__(self, top, commit, builder, thread):
        self.top, self.c, self.builder, self.thread = top, commit, builder, thread
        self.sha, self.short = commit["sha"], commit["short"]
        self.dir = f"{top}/c/{self.short}"
        self.results = f"{top}/results/{self.sha}"
        self.seconds, self.cost = {}, 0.0

    def git(self, *args):
        return subprocess.run(["git", *args], check=True, capture_output=True).stdout

    def prepare(self):
        for d in ("ctx", "out/findings", "inst", "work"):
            os.makedirs(f"{self.dir}/{d}")
        shutil.copytree(f"{os.path.dirname(HERE)}/prompts", f"{self.dir}/prompts")
        # No branch and no remote, so "git log --all" does not show later commits.
        pg, bare = f"{self.dir}/pg", f"{self.top}/git"
        self.git("init", "--quiet", pg)
        with open(f"{pg}/.git/objects/info/alternates", "w") as f:
            f.write(f"{bare}/objects\n")
        self.git("-C", pg, "checkout", "--quiet", "--detach", self.sha)
        with open(f"{self.dir}/ctx/commit.txt", "wb") as f:
            f.write(self.git("-C", bare, "show", "--format=fuller", "--stat", "--patch", self.sha))
        with open(f"{self.dir}/ctx/message.txt", "wb") as f:
            f.write(self.git("-C", bare, "show", "-s", "--format=%B", self.sha))
        if self.thread:
            subprocess.run([sys.executable, f"{HERE}/thread.py", f"{self.dir}/ctx/message.txt",
                            f"{self.dir}/ctx/thread.txt"], check=True)
        else:
            with open(f"{self.dir}/ctx/thread.txt", "w") as f:
                f.write("(left out on purpose)\n")

    def model(self, step):
        """Run one model step, keep its log, and say why it stopped if it failed."""
        turns, minutes = LIMITS[step]
        raw = f"{self.top}/logs/{self.short}-{step}.jsonl"
        builds = [f"{self.top}/inst/{s}" for s in (self.c["parent"], self.sha)] if step != "read" else []
        spoke = [time.time()]

        def over():
            """The model gave its last answer. A process it left behind can keep the command alive."""
            if time.time() - spoke[0] > 300:
                spoke[0] = time.time()
                say(self.short, f"{step} still running, {os.path.getsize(raw) // 1024} kB of log")
            with open(raw, "rb") as f:
                f.seek(max(0, os.path.getsize(raw) - 200_000))
                last = f.read().splitlines()[-1:]
            return bool(last) and b'"type":"result"' in last[0].replace(b": ", b":") and time.time() - os.path.getmtime(raw) > 60

        with open(raw, "w") as out, open(f"{self.dir}/prompts/{step}.md") as prompt:
            code = docker(f"pcr-{step}-{self.short}", minutes, [self.dir], [f"{self.top}/git", *builds],
                          ["claude", "-p", "--model", MODEL, "--max-turns", str(turns), "--verbose",
                           "--output-format", "stream-json", "--dangerously-skip-permissions",
                           "--disallowedTools", "WebFetch,WebSearch"],
                          cwd=self.dir, stdout=out, stdin=prompt, over=over,
                          env=[*(k for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY") if os.environ.get(k)),
                               "DISABLE_AUTOUPDATER=1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
                               # Nobody is there to wait for a server that does not start.
                               "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1", "PGCTLTIMEOUT=30",
                               "BASH_DEFAULT_TIMEOUT_MS=120000", "BASH_MAX_TIMEOUT_MS=180000"])
        messages, other = [], []
        with open(raw, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = SECRET.sub("<cut>", line)
                try:
                    messages.append(json.loads(line))
                except ValueError:
                    other.append(line.strip())
        save(f"{self.results}/{step}.log.json", messages)
        end = next((m for m in reversed(messages) if isinstance(m, dict) and m.get("type") == "result"), {})
        self.cost += end.get("total_cost_usd") or 0
        if code == 0 and end and not end.get("is_error"):
            return
        why = str(end.get("result") or end.get("subtype") or " ".join(other[-3:]) or "no output")[:300]
        if code == 124:
            raise OutOfTime(f"{step}: stopped after {minutes:g} minutes")
        if end.get("subtype") != "error_max_turns" and re.search(
                r"\blimit\b|authenticat|oauth|logged in|/login|api key|credit balance|\b401\b|\b403\b|\b429\b", why, re.I):
            raise OutOfService(why)
        raise Failed(f"{step}: {why}")

    def answers(self, name):
        data = load(f"{self.dir}/out/{name}")
        if not isinstance(data, list):
            raise Failed(f"{name} is missing or is not a list")
        return data

    def keep_what_is_there(self, why):
        """Out of time. Judge the findings so far, and report the other ideas as not tested."""
        out = f"{self.dir}/out"
        with open(f"{out}/summary.md", "a") as f:
            f.write(f"\n{why}\n")
        known = load(f"{out}/outcomes.json")
        known = known if isinstance(known, list) else []
        rest = self.answers("suspicions.json")[len(known):]
        save(f"{out}/outcomes.json", known + [
            {"title": i.get("title", "?") if isinstance(i, dict) else str(i), "outcome": "not_tested", "reason": why}
            for i in rest])

    def judge(self):
        """Run every check on both builds. No model takes part."""
        builds = [f"{self.top}/inst/{s}" for s in (self.c["parent"], self.sha)]
        proven = 0
        for f in sorted(glob.glob(f"{self.dir}/out/findings/*/")):
            f = f.rstrip("/")
            if not os.path.isfile(f"{f}/check.sh"):
                continue
            docker(f"pcr-judge-{self.short}", 45, [self.dir], [f"{self.top}/git", HERE, *builds],
                   ["bash", f"{HERE}/verify.sh", f, *builds], cwd=self.dir, network=False)
            proven += (load(f"{f}/verdict.json") or {}).get("verdict") in PROVEN
        return proven

    def step(self, name, work, *args):
        began = time.time()
        try:
            return work(*args)
        finally:
            self.seconds[name] = round(time.time() - began)
            say(self.short, f"{name} {self.seconds[name]}s")

    def run(self):
        self.step("prepare", self.prepare)
        self.step("read", self.model, "read")
        ideas = len(self.answers("suspicions.json"))
        # A missing file stops the review. It must not look clean.
        if not os.path.isfile(f"{self.dir}/out/worksheet.md"):
            raise Failed("the reading step left no worksheet")
        shutil.copy(f"{self.dir}/out/worksheet.md", self.results)
        shutil.copy(f"{self.dir}/out/suspicions.json", self.results)
        if self.c["tier"] != "deep" and not ideas:
            return
        for name, sha in (("parent", self.c["parent"]), ("commit", self.sha)):
            os.symlink(self.step("wait for build", self.builder.need, sha), f"{self.dir}/inst/{name}")
        try:
            self.step("prove", self.model, "prove")
        except OutOfTime as e:
            say(self.short, str(e))
            self.keep_what_is_there(str(e))
        if not os.path.isfile(f"{self.dir}/out/summary.md"):
            raise Failed("the review stopped before its summary")
        # Every idea from the reading step needs an answer, so none is lost.
        if len(self.answers("outcomes.json")) < ideas:
            raise Failed("some ideas have no answer")
        proven = self.step("judge", self.judge)
        # Copied before the second look, so that it can only add its own answer.
        shutil.copytree(f"{self.dir}/out", self.results, dirs_exist_ok=True, symlinks=True)
        if proven:
            self.step("second look", self.model, "refute")
            for r in glob.glob(f"{self.dir}/out/findings/*/refute.json"):
                shutil.copy(r, f"{self.results}/findings/{os.path.basename(os.path.dirname(r))}/")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", required=True)
    ap.add_argument("--pick", required=True)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--start-for", type=int, default=180, help="start no new commit after this many minutes")
    ap.add_argument("--thread", action="store_true", help="give the model the mailing list thread")
    a = ap.parse_args()
    top, commits = os.path.abspath(a.top), load(a.pick)["review"]
    if not (os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY")):
        sys.exit("set CLAUDE_CODE_OAUTH_TOKEN (from \"claude setup-token\") or ANTHROPIC_API_KEY")
    for c in commits:  # left over from a run that was cut off
        for old in (f"{top}/c/{c['short']}", f"{top}/results/{c['sha']}"):
            shutil.rmtree(old, ignore_errors=True)
    for d in ("build", "inst", "ccache", "c", "logs", "results"):
        os.makedirs(f"{top}/{d}", exist_ok=True)

    began, lock = time.time(), threading.Lock()
    state = {"again": [c["sha"] for c in commits], "stopped": "", "commits": {}}
    save(f"{top}/results/run.json", state)
    builder = Builder(top, commits, 2 * a.parallel + 6)
    builder.start()

    def one(c):
        with lock:
            if state["stopped"] or time.time() - began > a.start_for * 60:
                return
        try:
            review(Review(top, c, builder, a.thread), c)
        finally:
            builder.release(c)
            shutil.rmtree(f"{top}/c/{c['short']}", ignore_errors=True)

    def review(r, c):
        os.makedirs(r.results)
        save(f"{r.results}/status.json", {"finished": False})
        why = ""
        try:
            r.run()
        except OutOfService as e:
            say(r.short, f"OUT OF SERVICE: {e}")
            with lock:
                state["stopped"] = str(e)
            return
        except Exception as e:  # one broken commit must not stop the others
            why = str(e) or type(e).__name__
            say(r.short, f"FAILED: {why}")
        save(f"{r.results}/status.json", {"finished": not why, "why": why})
        with lock:
            state["again"].remove(c["sha"])
            state["commits"][c["sha"]] = {"seconds": r.seconds, "cost": round(r.cost, 2)}
            save(f"{top}/results/run.json", state)

    with concurrent.futures.ThreadPoolExecutor(a.parallel) as pool:
        for job in [pool.submit(one, c) for c in commits]:
            job.result()
    builder.stop()
    state["minutes"] = round((time.time() - began) / 60)
    save(f"{top}/results/run.json", state)
    cost = sum(c["cost"] for c in state["commits"].values())
    print(f"{len(state['commits'])} of {len(commits)} commits in {state['minutes']} minutes, {cost:.2f} USD at API prices")
    if state["stopped"]:
        print(f"::error::Stopped early: {state['stopped']}")


if __name__ == "__main__":
    main()
