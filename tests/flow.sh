#!/bin/bash
# Runs review.py from end to end with recorded model answers, so it costs
# nothing. The builds and the judge are real.
#   tests/flow.sh <top> <recordings> [commit...]
# <top>/git is a bare clone of PostgreSQL. <recordings> has one directory per
# commit id, as review.py writes them. Compares the new verdicts with the old.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd) top=$(cd "$1" && pwd) rec=$(cd "$2" && pwd); shift 2
docker build -q -t pcr --build-arg USER_ID="$(id -u)" - <"$here/../Dockerfile"
ctx=$(mktemp -d); cp "$here"/replay/{Dockerfile,claude} "$ctx/"; cp -r "$rec" "$ctx/runs"
docker build -q -t pcr-replay "$ctx"
python3 "$here/../scripts/pick.py" --repo "$top/git" --commits "${*:-$(ls "$rec")}" --out "$top/pick.json"
PCR_IMAGE=pcr-replay CLAUDE_CODE_OAUTH_TOKEN=not-a-real-token \
  python3 "$here/../scripts/review.py" --top "$top" --pick "$top/pick.json" --parallel "${PARALLEL:-3}" --start-for "${START_FOR:-180}"
python3 "$here/../scripts/report.py" "$top/pick.json" "$top/results" "$top/report.md"
grep -rlE 'sk-ant-x' "$top/results" && { echo "WRONG: a token is in the results"; exit 1; }
grep -rl 'changed later' "$top/results" && { echo "WRONG: the second look changed the results"; exit 1; }
for v in "$rec"/*/findings/*/verdict.json; do
  n=$top/results/${v#"$rec"/}
  [ -d "$(dirname "$(dirname "$(dirname "$n")")")" ] || continue
  echo "$(echo "${v#"$rec"/}" | cut -c1-11,41-52) was $(jq -r .verdict "$v"), now $(jq -r .verdict "$n" 2>/dev/null || echo missing)"
done
