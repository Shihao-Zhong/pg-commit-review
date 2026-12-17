#!/bin/bash
# Build and install one PostgreSQL commit. Runs inside the image.
#
#   build.sh <top> <sha>       installs into <top>/inst/<sha>
#
# cassert and injection points are on, so a broken assumption fails loudly.
# The test extensions (injection_points and friends) are installed too. Optional
# libraries are required here, so a missing one stops the build instead of
# quietly leaving a feature untested.
#
# All commits share one source tree and one build directory, so only what
# changed between two commits is compiled again.
set -uo pipefail
top=$1 sha=$2
tree="$top/build/src" build="$top/build/bld" prefix="$top/inst/$sha" log="$top/build/$sha.log"
export CC="ccache gcc" CCACHE_DIR="$top/ccache" CCACHE_MAXSIZE=400M

compile() {
  if [ ! -d "$tree/.git" ]; then
    git init --quiet "$tree" || return
    echo "$top/git/objects" >"$tree/.git/objects/info/alternates"
  fi
  git -C "$tree" checkout --quiet --force --detach "$sha" || return
  if [ -d "$build" ]; then
    meson configure "$build" -Dprefix="$prefix" || return
  else
    meson setup "$build" "$tree" \
      --prefix="$prefix" --libdir=lib --buildtype=debugoptimized \
      -Dcassert=true -Dinjection_points=true -Dtap_tests=enabled \
      -Ddocs=disabled -Ddocs_pdf=disabled -Dllvm=disabled \
      -Dicu=enabled -Dssl=openssl -Dlz4=enabled -Dzstd=enabled -Dlibxml=enabled \
      -Dzlib=enabled -Dreadline=enabled || return
  fi
  ninja -C "$build" install install-test-files
}

if ! compile >"$log" 2>&1; then
  # Files left from another commit can break a build. Try once from scratch.
  mv "$build" "$build.broken-$sha" 2>/dev/null
  echo "=== again, from scratch" >>"$log"
  if ! compile >>"$log" 2>&1; then
    grep -nE 'error:|FAILED' "$log" | head -40
    tail -20 "$log"
    exit 1
  fi
fi
"$prefix/bin/postgres" --version
