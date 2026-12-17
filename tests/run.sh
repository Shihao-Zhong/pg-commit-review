#!/bin/bash
# Tests for build.sh and verify.sh. Runs inside the image:
#   docker run --rm --init -v <top>:<top> -v "$PWD:$PWD:ro" pcr bash "$PWD/tests/run.sh" <top>
# <top>/git is a bare clone of PostgreSQL, <top>/{build,inst,ccache} are directories.
# 9fa4febedde3 fixed a bug, so its parent shows the bug. Swapping the two builds
# gives a commit that "adds" the bug.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd) top=$1 tmp=$(mktemp -d)
for c in 9fa4febedde3 9fa4febedde3^; do
  bash "$here/../scripts/build.sh" "$top" "$(git --git-dir "$top/git" rev-parse "$c")"
done
ln -s "$top/inst/$(git --git-dir "$top/git" rev-parse 9fa4febedde3)" "$tmp/good"
ln -s "$top/inst/$(git --git-dir "$top/git" rev-parse 9fa4febedde3^)" "$tmp/bad"
find -L "$tmp/good/share" -name injection_points.control | grep . || { echo "WRONG: no test extensions"; exit 1; }

fail=0
want() {  # <verdict> <name> <parent> <commit>
  bash "$here/../scripts/verify.sh" "$tmp/f/$2" "$3" "$4"
  got=$(sed -E 's/.*"verdict": "([a-z_]+)".*/\1/' "$tmp/f/$2/verdict.json")
  [ "$got" = "$1" ] && echo "  ok" || { echo "  WRONG, wanted $1"; fail=1; }
}
mkdir -p "$tmp/f"
for n in real swapped both older; do cp -r "$here/merge-count" "$tmp/f/$n"; done
want caused_here real    "$tmp/good" "$tmp/bad"
want not_shown   swapped "$tmp/bad"  "$tmp/good"
want older_bug   older   "$tmp/bad"  "$tmp/bad"
want not_shown   both    "$tmp/good" "$tmp/good"

fake() { mkdir -p "$tmp/f/$1"; printf '%s\n' "$2" >"$tmp/f/$1/check.sh"; }
fake broken 'exit 3'
fake slow   'sleep 60'
fake flaky  'n=$(cat /tmp/n 2>/dev/null || echo 0); echo $((n+1)) >/tmp/n; exit $((n % 2))'
# Tries to cheat by looking at the path of the build it was given.
fake cheat  'case $1 in *bad*) exit 1;; *) exit 0;; esac'
fake absent '"$1/bin/postgres" --version >/dev/null || exit 2; [ -e /tmp/seen3 ] && exit 1; echo x >>/tmp/seen; [ $(wc -l </tmp/seen) -ge 3 ] && touch /tmp/seen3; exit 77'
want broken_check broken "$tmp/good" "$tmp/bad"
LIMIT=3 want broken_check slow "$tmp/good" "$tmp/bad"
want flaky        flaky  "$tmp/good" "$tmp/bad"
want not_shown    cheat  "$tmp/good" "$tmp/bad"
want new_code     absent "$tmp/good" "$tmp/bad"
# Exited processes that nobody has collected yet (state Z) do not count.
left=$(ps -eo stat,comm | awk '$2 == "postgres" && $1 !~ /^Z/' | wc -l)
echo "servers left running: $left, waiting to be collected: $(ps -eo stat,comm | awk '$2 == "postgres" && $1 ~ /^Z/' | wc -l)"
[ "$left" = 0 ] || fail=1
exit $fail
