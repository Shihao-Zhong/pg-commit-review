#!/bin/bash
# Decide, without any model, whether a finding is real and whether this commit
# caused it.
#
#   verify.sh <finding dir> <parent prefix> <commit prefix>
#
# The finding dir holds check.sh. It is called as
#   check.sh <install prefix> <empty work dir> <port>
# and must exit
#   0   the server behaves correctly
#   1   the bug shows
#   77  the feature does not exist in this build
# Anything else, including a timeout, means the check itself is broken.
#
# Each build is tried RUNS times. The result goes to <finding dir>/verdict.json:
#   caused_here   parent is correct, commit shows the bug
#   new_code      parent has no such feature, commit shows the bug
#   older_bug     both show the bug
#   not_shown     the commit behaves correctly
#   flaky         runs of the same build disagree
#   broken_check  the check failed for some other reason
set -uo pipefail
dir=$(cd "$1" && pwd) parent=$2 commit=$3
RUNS=${RUNS:-3} LIMIT=${LIMIT:-300}
mkdir -p "$dir/logs"

# check.sh must not be able to tell the builds apart by path, so each one is
# reached through a link with a random name.
links=$(mktemp -d)
trap 'unlink "$links/$a" 2>/dev/null; unlink "$links/$b" 2>/dev/null; rmdir "$links" 2>/dev/null' EXIT
a=$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')
b=$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')
ln -s "$parent" "$links/$a"
ln -s "$commit" "$links/$b"

port=${BASE_PORT:-61000}
run_build() {  # <label> <link>: prints one exit code per run
  local i work rc
  for i in $(seq "$RUNS"); do
    work=$(mktemp -d)
    port=$((port + 10))
    timeout -k 10 "$LIMIT" bash "$dir/check.sh" "$2" "$work" "$port" \
      >"$dir/logs/$1-$i.log" 2>&1
    rc=$?
    echo "exit code $rc" >>"$dir/logs/$1-$i.log"
    # A check that forgets to stop its server must not disturb the next run.
    for pidfile in $(find "$work" -name postmaster.pid 2>/dev/null); do
      kill -QUIT "$(head -1 "$pidfile")" 2>/dev/null
    done
    echo "$rc"
  done
}

p=$(run_build parent "$links/$a" | sort -u | paste -sd, -)
port=$((port + 1000))
c=$(run_build commit "$links/$b" | sort -u | paste -sd, -)

case "$p/$c" in
  0/1)      verdict=caused_here ;;
  77/1)     verdict=new_code ;;
  1/1)      verdict=older_bug ;;
  0/0|1/0|77/0) verdict=not_shown ;;
  *,*)      verdict=flaky ;;
  *)        verdict=broken_check ;;
esac

printf '{"verdict": "%s", "parent_exit": "%s", "commit_exit": "%s", "runs": %d}\n' \
  "$verdict" "$p" "$c" "$RUNS" >"$dir/verdict.json"
echo "$(basename "$dir"): $verdict (parent $p, commit $c, $RUNS runs each)"
