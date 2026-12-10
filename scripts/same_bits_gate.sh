#!/usr/bin/env bash
# The same-bits gate: this checkout against a base commit, bit for bit
# (docs/development.md, "Same-bits gate").
#
#   bash scripts/same_bits_gate.sh <base>        # a commit, tag or branch
#   make same-bits BASE=<base>                   # the same
#
# It makes a temporary worktree of <base> under /tmp, writes the runs of
# scripts/same_bits_run.py from each side (the public demo; one environment,
# PYTHONPATH pointing at that side's src), compares the two folders with
# `python -m nebula3d.validation same-bits`, and removes the worktree. Both
# sides are run by THIS checkout's runner with this checkout's settings, and
# compared by this checkout's same_bits, so a base that has no runner of its
# own (any commit from before the gate) is run all the same. A base that
# cannot run this checkout's runner fails the gate with a message.
#
# A volume of your own is run too when the environment names it (nothing of it
# is written into the repository):
#
#   NEBULA3D_SAME_BITS_INPUT=/path/to/raw.nxs \
#   NEBULA3D_SAME_BITS_SETTINGS=/path/to/settings.json \
#   make same-bits BASE=<base>
#
# Other settings: PY (the interpreter, as scripts/check.sh chooses it),
# NEBULA3D_SAME_BITS_N (the demo's grid points per axis, default 161),
# NEBULA3D_SAME_BITS_KEEP=1 (keep the outputs; they are kept anyway when the
# two sides differ, and their folder is printed).
#
# Exit code: 0 identical, 1 different, 2 the gate could not run.
set -uo pipefail

BASE="${1:-${BASE:-}}"
if [ -z "$BASE" ]; then
    echo "usage: bash scripts/same_bits_gate.sh <base commit>   (or: make same-bits BASE=<base>)" >&2
    exit 2
fi
REPO="$(git rev-parse --show-toplevel 2>/dev/null)" \
    || REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO" || exit 2
BASE_SHA="$(git rev-parse --verify --quiet "${BASE}^{commit}")" || {
    echo "[same-bits] no such commit: $BASE" >&2
    exit 2
}
if [ -z "${PY:-}" ]; then
    MAIN="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)")"
    for cand in "$REPO/.venv/bin/python" "$MAIN/.venv/bin/python"; do
        if [ -x "$cand" ]; then PY="$cand"; break; fi
    done
    PY="${PY:-python3}"
fi
export MPLCONFIGDIR="${MPLCONFIGDIR:-/tmp/mpl}"

WORK="$(mktemp -d /tmp/nebula3d-same-bits.XXXXXX)" || exit 2
BASE_SRC="$WORK/base-src"
keep="${NEBULA3D_SAME_BITS_KEEP:-}"
cleanup() {
    git -C "$REPO" worktree remove --force "$BASE_SRC" >/dev/null 2>&1
    git -C "$REPO" worktree prune >/dev/null 2>&1
    if [ -z "$keep" ]; then
        rm -rf "$WORK"
    else
        echo "[same-bits] outputs kept in $WORK"
    fi
}
trap cleanup EXIT

echo "[same-bits] head $(git rev-parse --short HEAD)$([ -z "$(git status --porcelain -- src scripts)" ] || echo ' + uncommitted changes') against base $(git rev-parse --short "$BASE_SHA") ($BASE)"
git worktree add --detach "$BASE_SRC" "$BASE_SHA" >/dev/null 2>&1 || {
    echo "[same-bits] could not make a worktree of $BASE_SHA under $WORK" >&2
    exit 2
}

side() {  # side <name> <src>: this checkout's runner on the package in <src>
    local name="$1" src="$2" t0=$SECONDS found
    found="$(PYTHONPATH="$src" "$PY" -c 'import nebula3d, pathlib; print(pathlib.Path(nebula3d.__file__).resolve().parent.parent)')" || return 1
    if [ "$found" != "$(cd "$src" && pwd -P)" ]; then
        echo "[same-bits] $name: nebula3d resolves to $found, not $src" >&2
        return 1
    fi
    # --own-demo: each side also builds the demo with its own package (into
    # its demo folder, compared); the runs read the one shared build.
    local demo=(--out "$WORK/$name/demo" --demo-root "$WORK/input" --own-demo
                --n "${NEBULA3D_SAME_BITS_N:-161}")
    PYTHONPATH="$src" "$PY" "$REPO/scripts/same_bits_run.py" "${demo[@]}" || return 1
    # Each run's folder holds the files the runner states for it, no others:
    # a run that wrote nothing, or less, is not compared as if it had.
    PYTHONPATH="$REPO/src" "$PY" "$REPO/scripts/same_bits_run.py" "${demo[@]}" --check-outputs \
        || return 3
    if [ -n "${NEBULA3D_SAME_BITS_INPUT:-}" ]; then
        local volume=(--out "$WORK/$name/volume" --input "$NEBULA3D_SAME_BITS_INPUT")
        if [ -n "${NEBULA3D_SAME_BITS_SETTINGS:-}" ]; then
            volume+=(--settings "$NEBULA3D_SAME_BITS_SETTINGS")
        fi
        PYTHONPATH="$src" "$PY" "$REPO/scripts/same_bits_run.py" "${volume[@]}" || return 1
        PYTHONPATH="$REPO/src" "$PY" "$REPO/scripts/same_bits_run.py" "${volume[@]}" \
            --check-outputs || return 3
    fi
    echo "[same-bits] $name side: $((SECONDS - t0)) s"
}

# The head first: it builds the demo's raw volume, which both sides read.
side head "$REPO/src"
case $? in
    0) ;;
    3) echo "[same-bits] the head's runs did not write the files they state (above)" >&2; exit 2 ;;
    *) echo "[same-bits] the head's runs failed" >&2; exit 2 ;;
esac
side base "$BASE_SRC/src"
case $? in
    0) ;;
    3) echo "[same-bits] the base's runs did not write the files they state (above)" >&2; exit 2 ;;
    *)
        echo "[same-bits] the base ($(git rev-parse --short "$BASE_SHA")) could not run this checkout's runner" >&2
        echo "            (scripts/same_bits_run.py). If the runner or its settings changed here, that" >&2
        echo "            change goes into a pull request of its own, merged first: the gate compares" >&2
        echo "            two sides run the same way." >&2
        exit 2 ;;
esac

PYTHONPATH="$REPO/src" "$PY" -m nebula3d.validation same-bits "$WORK/base" "$WORK/head"
status=$?
if [ "$status" -ne 0 ]; then
    keep=1
    echo "[same-bits] FAILED: the base (A) and the head (B) differ" >&2
    exit 1
fi
echo "[same-bits] passed: the head's outputs are the base's, bit for bit"
exit 0
