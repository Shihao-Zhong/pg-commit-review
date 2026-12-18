# Post-commit review

Reviews every commit that lands in PostgreSQL master, and reports a problem only
when a test shows it.

## Set it up

You need the [GitHub CLI](https://cli.github.com) and a Claude plan or an API key.

    gh repo clone Shihao-Zhong/pg-commit-review
    cd pg-commit-review
    ./setup

It makes a private repository in your account, asks you to log in to Claude, and
starts a first review of a commit with a known bug. After that it reviews the new
commits once a day and opens an issue when it finds something. GitHub may start
the daily run some hours late. Nothing is ever sent to a mailing list.

## Or review one commit on your own machine

You need Docker, git and python3. This does not use GitHub.

    ./review 708eb515812

The report is a Markdown file in the current directory.

## Turn it off, change the token, update

    gh variable set DAILY_REVIEW --body off --repo <you>/pg-post-commit-review
    ./setup                        # run it again to put in a new token
    ./update                       # get the newest version of this tool

## Change the prompts

The three steps that use a model each read one file. They are plain Markdown.

- `prompts/read.md` tells it how to read a commit and what to suspect.
- `prompts/prove.md` tells it how to test an idea.
- `prompts/refute.md` tells it how to do the second look and how to set a severity.

Edit them, and try the result on your own machine with `./review <commit>`, which
uses the files in this directory. Then put them into your repository.

    git commit -am "Change the prompts" && ./update

The next run uses them. A plain `git push` is refused, because the daily run adds
commits of its own to your repository. `./update` merges those first, and it
keeps your changes when a new version of this tool arrives.

Keep the names and the fields of the files that a prompt asks the model to write,
such as `out/suspicions.json`, because the scripts read them.

## What it does

1. **Pick.** Once a day it lists the commits since last time. All of them are
   reviewed, except those that touch only docs, tests or CI. The report names
   the skipped ones.
2. **Read.** A model fills in a worksheet: what can reach each new line, every
   caller of each changed function, the same bug next door, claims in the
   comments that may be false, what worked before. The result is a list of
   ideas. A small commit with no ideas stops here.
3. **Prove.** The commit and its parent are built with assertions on. The model
   tests each idea on both builds and turns what fails into a script.
4. **Judge.** `scripts/verify.sh` runs that script three times on each build,
   without telling it which build is which. No model takes part in this step.
   A finding counts when this commit shows the bug. The result also says if the
   parent was fine, had no such feature, or had the same bug already.
5. **Second look.** Another model run repeats each case by hand. It rejects what
   is not real or is documented, and gives the rest a severity.
6. **Report.** One issue per run, and none when there is nothing to look at. High
   and medium findings come first, then real but small ones in one line each,
   then what was rejected and why, ideas nobody tested, commits with nothing
   proven, and reviews that failed. It never sends mail.

## How it runs

Three jobs, one after the other: `pick`, `review`, `publish`. One machine reviews
all commits of the day, because GitHub counts machine time.

`scripts/review.py` runs the `review` job. One thread builds the commits in order
in a single build directory. The parent of one commit is usually the commit
before it, so most builds only compile what changed. Three other threads take one
commit each and run steps 2 to 5.

Every step runs in its own container. It sees the files of its own commit and the
two builds, which it cannot change. The judge runs without a network.

`state/last-sha` is the last commit that needs no more work. A commit that nobody
got to, because the time or the plan's limit ran out, comes back in the next run.

## Things to know

- The repository must stay **private**, because a finding may be a security
  problem. The workflow stops in a public one.
- Reviews use your Claude plan or API key. At API prices a commit costs about 2
  dollars, a large one about 3.50. GitHub counts the minutes of the machine.
- To review some commits by hand on GitHub, start the workflow from the Actions
  tab and put the commit ids in `commits`.
- The daily run fails, and reviews nothing, when less than an hour is left of 1800
  Actions minutes in the month. The repository variable `MINUTES_LIMIT` changes
  that. It cannot see the minutes of other repositories.
- If every review in a run fails, for example because the token expired, the
  starting point does not move.
- Commands the model runs can read the Claude token of its own process. The
  mailing list thread is text anyone can write, so it is left out. The `thread`
  input of a run by hand puts it in.
- The report can repeat something the list already discussed. Search before you
  send anything.

## Tests

None of them needs a model.

    python3 tests/test_report.py <postgres clone>    # picking commits, the report
    python3 tests/test_review.py <postgres clone>    # the order of steps, failures, limits
    tests/run.sh                                     # builds and the judge, see its header
    tests/flow.sh <top> <recordings>                 # a whole run with recorded answers
