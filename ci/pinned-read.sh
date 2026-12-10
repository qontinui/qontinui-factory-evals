#!/usr/bin/env bash
# ci/pinned-read.sh -- a CI STAND-IN for the subset of qontinui-claude-config's
# scripts/lib/pinned-read.sh that weekly/snapshot.py and its offline suites use.
#
# The real reader lives in the private qontinui-claude-config repository, at
# scripts/lib/pinned-read.sh; this public repository's CI cannot check it out,
# so without this file tests/test_snapshot_suites.py and the provenance tests of
# tests/test_snapshot_sources.py would be SKIPPED there. CI points
# $SNAPTEST_PINNED_READ here explicitly (.github/workflows/ci.yml); nothing else
# looks for this file, and a local run keeps finding the real one.
#
# It is NOT a second implementation for the weekly run: weekly/run.py takes
# pinned-read.sh from the qontinui-claude-config checkout it is given (--ccfg)
# and never from here. Implemented, with the real reader's exit-state contract:
#
#   [--root <dir>] sha <ref>                     0 resolved, the commit sha on stdout | 2 UNKNOWN
#   [--root <dir>] cat <ref> <path>              0 FOUND, the blob on stdout | 1 MISSING_AT_REF | 2 UNKNOWN
#   [--root <dir>] cat <ref> <path> --save <f>   0 FOUND, the blob written to <f> and its provenance to <f>.pin,
#                                                nothing on stdout | 1 MISSING_AT_REF | 2 UNKNOWN; in every non-zero
#                                                state neither file is written
#
# The ref is resolved to a commit (`rev-parse --verify -q <ref>^{commit}`) once
# per call; an unresolvable ref is UNKNOWN (2), never MISSING. A path is FOUND
# only when `cat-file -t <sha>:<path>` is `blob`: absent is MISSING_AT_REF with
# type=none, a directory MISSING_AT_REF with its type (tree). An empty, absolute
# or ./ ../ path is UNKNOWN. Each cat prints one line to stderr,
#
#   pin: ref=<ref> sha=<40hex|UNKNOWN> path=<path> state=<FOUND|MISSING_AT_REF|UNKNOWN> type=<blob|tree|none|UNKNOWN> measured=<UTC>
#
# (ref and path percent-encoded for %, space and tab), and a --save sidecar is
# that line, then blob=, root=, ref= and path= lines. Every other verb of the
# real reader (exists, grep, recheck) answers 2 here.
set -uo pipefail

for v in GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_NAMESPACE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES \
         GIT_INDEX_FILE GIT_GLOB_PATHSPECS GIT_NOGLOB_PATHSPECS GIT_ICASE_PATHSPECS GIT_LITERAL_PATHSPECS; do
  unset "$v"
done

U=UNKNOWN
g() { git --no-optional-locks -c core.quotePath=false -C "$root" "$@"; }
enc() { local s="${1-}"; s="${s//%/%25}"; s="${s// /%20}"; s="${s//$'\t'/%09}"; printf '%s' "$s"; }
line() {
  printf 'pin: ref=%s sha=%s path=%s state=%s type=%s measured=%s\n' "$(enc "$1")" "$2" "$(enc "$3")" "$4" "$5" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || printf %s "$U")"
}
resolve() { g rev-parse --verify -q "${1}^{commit}" 2>/dev/null; }

root=""
if [ "${1-}" = --root ]; then
  [ $# -ge 2 ] || { echo "pinned-read (CI stand-in): --root needs a value" >&2; exit 2; }
  root=$2; shift 2
fi
[ -n "$root" ] || root=$PWD
verb=${1-}; shift || true

case "$verb" in
  sha)
    [ $# -eq 1 ] || { echo "pinned-read (CI stand-in): sha needs <ref>" >&2; exit 2; }
    sha=$(resolve "$1") || sha=""
    [ -n "$sha" ] || exit 2
    printf '%s\n' "$sha"; exit 0 ;;
  cat)
    if [ $# -eq 2 ]; then save=""
    elif [ $# -eq 4 ] && [ "$3" = --save ] && [ -n "$4" ]; then save=$4
    else echo "pinned-read (CI stand-in): cat needs <ref> <path> [--save <file>]" >&2; exit 2; fi
    ref=$1; path=$2
    case "$path" in ""|.|..|./*|../*|/*) line "$ref" "$U" "$path" "$U" "$U" >&2; exit 2 ;; esac
    if [ -n "$save" ]; then
      case "$ref$path$save" in *$'\n'*) line "$ref" "$U" "$path" "$U" "$U" >&2; exit 2 ;; esac
      case "$save" in /*) ;; *) save="$PWD/$save" ;; esac
      if [ ! -d "${save%/*}" ] || [ -d "$save" ]; then line "$ref" "$U" "$path" "$U" "$U" >&2; exit 2; fi
    fi
    sha=$(resolve "$ref") || sha=""
    [ -n "$sha" ] || { line "$ref" "$U" "$path" "$U" "$U" >&2; exit 2; }
    typ=$(g cat-file -t "${sha}:${path}" 2>/dev/null) || typ=""
    case "$typ" in
      blob) ;;
      "") line "$ref" "$sha" "$path" MISSING_AT_REF none >&2; exit 1 ;;
      *) line "$ref" "$sha" "$path" MISSING_AT_REF "$typ" >&2; exit 1 ;;
    esac
    if [ -z "$save" ]; then
      out=$(mktemp) || { line "$ref" "$sha" "$path" "$U" blob >&2; exit 2; }
      if g cat-file blob "${sha}:${path}" >"$out" 2>/dev/null; then
        line "$ref" "$sha" "$path" FOUND blob >&2; cat "$out"; rm -f "$out"; exit 0
      fi
      rm -f "$out"; line "$ref" "$sha" "$path" "$U" blob >&2; exit 2
    fi
    oid=$(g rev-parse --verify -q "${sha}:${path}" 2>/dev/null) || oid=""
    abs_root=$(cd "$root" 2>/dev/null && pwd) || abs_root=""
    if ! [[ "$oid" =~ ^[0-9a-f]{40}$ ]] || [ -z "$abs_root" ]; then line "$ref" "$sha" "$path" "$U" blob >&2; exit 2; fi
    tmpc="$save.pin-save.$$"; tmps="$save.pin.pin-save.$$"
    found=$(line "$ref" "$sha" "$path" FOUND blob)
    if g cat-file blob "$oid" >"$tmpc" 2>/dev/null \
       && printf '%s\nblob=%s\nroot=%s\nref=%s\npath=%s\n' "$found" "$oid" "$abs_root" "$ref" "$path" >"$tmps" \
       && mv -f "$tmpc" "$save" && mv -f "$tmps" "$save.pin"; then
      printf '%s\n' "$found" >&2; exit 0
    fi
    rm -f "$tmpc" "$tmps"; line "$ref" "$sha" "$path" "$U" blob >&2; exit 2 ;;
  *)
    echo "pinned-read (CI stand-in): verb '$verb' is not in the subset this stand-in implements" >&2; exit 2 ;;
esac
