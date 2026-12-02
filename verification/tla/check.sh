#!/bin/zsh
# Model-check concurrent ssh_config edits with TLC (TLA+ tools v1.7.4).
#
#     verification/tla/check.sh                   # the code as it is   (current.cfg)
#     verification/tla/check.sh fixed             # the proposed fix    (fixed.cfg)
#     verification/tla/check.sh current NoLostServer   # one invariant, for its own shortest trace
#
# Needs Java 11+; uses $JAVA, else java on PATH, else Homebrew's openjdk. Downloads
# tla2tools.jar once into verification/.tools (git-ignored) and checks its size and SHA-256.
set -euo pipefail
here="${0:A:h}"
mode="${1:-current}"
only="${2:-}"
jar="$here/../.tools/tla2tools.jar"
url="https://github.com/tlaplus/tlaplus/releases/download/v1.7.4/tla2tools.jar"
size=2274532
sha256="936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"
# macOS ships a /usr/bin/java stub that fails without a JDK, so take the first one that runs.
java=""
for candidate in "${JAVA:-}" /opt/homebrew/opt/openjdk/bin/java /usr/local/opt/openjdk/bin/java "$(command -v java || true)"; do
  if [[ -n "$candidate" ]] && "$candidate" -version >/dev/null 2>&1; then java="$candidate"; break; fi
done
[[ -n "$java" ]] || { echo "no working Java; install one (macOS: brew install openjdk)" >&2; exit 1; }

if [[ ! -f "$jar" ]]; then
  mkdir -p "${jar:h}"
  curl -fsSL -o "$jar.part" "$url"
  mv "$jar.part" "$jar"
fi
[[ $(wc -c < "$jar" | tr -d ' ') == $size ]] || { echo "unexpected tla2tools.jar size; delete $jar and retry" >&2; exit 1; }
actual=$(shasum -a 256 "$jar" | cut -d' ' -f1)
if [[ $actual != $sha256 ]]; then
  echo "tla2tools.jar SHA-256 is $actual, expected $sha256" >&2; exit 1
fi

cd "$here"
config="$mode.cfg"
if [[ -n "$only" ]]; then  # TLC stops at the first broken invariant, so check one at a time
  config="${TMPDIR:-/tmp}/binjari-$mode-$only.cfg"
  sed "s/^INVARIANTS .*/INVARIANTS TypeOK $only/" "$mode.cfg" > "$config"
fi
# -deadlock: a state where every request has finished is a normal end, not a deadlock.
"$java" -XX:+UseParallelGC -cp "$jar" tlc2.TLC -workers 1 -deadlock -cleanup \
  -config "$config" -metadir "${TMPDIR:-/tmp}/binjari-tlc" MC.tla
