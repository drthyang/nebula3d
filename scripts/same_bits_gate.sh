#!/usr/bin/env bash
# The same-bits gate: this checkout against a base commit, bit for bit
# (docs/development.md, "Same-bits gate").
#
#   bash scripts/same_bits_gate.sh <base>        # a commit, tag or branch
#   make same-bits BASE=<base>                   # the same
#
# It makes a temporary worktree of <base> under /tmp, writes the runs of
# scripts/same_bits_run.py from each side (the public demo, and the oblique run
# on a hexagonal cell; one environment,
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
# Exit code: 0 identical, 1 different, 2 otherwise: the gate could not run,
# the comparison could not compare something or compared nothing, or the
# runs did not write the files the runner states (the comparison's report is
# printed all the same, so everything that changed is shown).
set -uo pipefail

BASE="${1:-${BASE:-}}"
if [ -z "$BASE" ]; then
    echo "usage: bash scripts/same_bits_gate.sh <base commit>   (or: make same-bits BASE=<base>)" >&2
    exit 2
fi
# The checkout this script belongs to, wherever it is called from: running a
# worktree's script from another checkout gates that worktree. The caller's
# checkout only when the script's own folder is not one.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd -P)"
if [ ! -d "$REPO/src/nebula3d" ] || ! git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1; then
    REPO="$(git rev-parse --show-toplevel 2>/dev/null)" || {
        echo "[same-bits] not in a checkout of nebula3d" >&2
        exit 2
    }
fi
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

# The gate's own folder, by its real path (macOS: /private/tmp), as git
# records a worktree's. Checked before anything can remove it: only a folder
# named nebula3d-same-bits.* is ever the gate's.
WORK="$(mktemp -d /tmp/nebula3d-same-bits.XXXXXX)" || exit 2
if [ -z "$WORK" ] || [ ! -d "$WORK" ]; then
    echo "[same-bits] could not make a work folder" >&2
    exit 2
fi
WORK="$(cd "$WORK" && pwd -P)" || exit 2
case "$WORK" in
    */nebula3d-same-bits.??????) ;;
    *) echo "[same-bits] unexpected work folder: $WORK" >&2; exit 2 ;;
esac
BASE_SRC="$WORK/base-src"
keep="${NEBULA3D_SAME_BITS_KEEP:-}"
cleanup() {
    # The gate's own worktree only (never a prune of the others): removed, or
    # if that fails, its registration, found by the folder it names.
    if ! git -C "$REPO" worktree remove --force "$BASE_SRC" >/dev/null 2>&1; then
        local admin
        for admin in "$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir)"/worktrees/*; do
            if [ -f "$admin/gitdir" ] && [ "$(cat "$admin/gitdir")" = "$BASE_SRC/.git" ]; then
                rm -rf "$admin"
            fi
        done
    fi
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
                --n "${NEBULA3D_SAME_BITS_N:-161}") as_stated=1
    PYTHONPATH="$src" "$PY" "$REPO/scripts/same_bits_run.py" "${demo[@]}" || return 1
    # Each run's folder holds the files the runner states for it, no others:
    # a run that wrote nothing, or less, does not pass. The comparison runs
    # all the same, so that everything that changed is shown.
    PYTHONPATH="$REPO/src" "$PY" "$REPO/scripts/same_bits_run.py" "${demo[@]}" --check-outputs \
        || as_stated=0
    # The oblique run: the defaults on a hexagonal cell (its raw volume built
    # once beside the demo's), where code that treats the reciprocal axes as
    # orthogonal moves what the cubic demo cannot show (THY-121).
    local oblique=(--out "$WORK/$name/oblique" --demo-root "$WORK/input" --oblique)
    PYTHONPATH="$src" "$PY" "$REPO/scripts/same_bits_run.py" "${oblique[@]}" || return 1
    PYTHONPATH="$REPO/src" "$PY" "$REPO/scripts/same_bits_run.py" "${oblique[@]}" \
        --check-outputs || as_stated=0
    if [ -n "${NEBULA3D_SAME_BITS_INPUT:-}" ]; then
        local volume=(--out "$WORK/$name/volume" --input "$NEBULA3D_SAME_BITS_INPUT")
        if [ -n "${NEBULA3D_SAME_BITS_SETTINGS:-}" ]; then
            volume+=(--settings "$NEBULA3D_SAME_BITS_SETTINGS")
        fi
        PYTHONPATH="$src" "$PY" "$REPO/scripts/same_bits_run.py" "${volume[@]}" || return 1
        PYTHONPATH="$REPO/src" "$PY" "$REPO/scripts/same_bits_run.py" "${volume[@]}" \
            --check-outputs || as_stated=0
    fi
    echo "[same-bits] $name side: $((SECONDS - t0)) s"
    [ "$as_stated" -eq 1 ] || return 3
}

# The head first: it builds the demo's raw volume, which both sides read.
not_stated=""
side head "$REPO/src"
case $? in
    0) ;;
    3) not_stated="the head's" ;;
    *) echo "[same-bits] the head's runs failed" >&2; exit 2 ;;
esac
side base "$BASE_SRC/src"
case $? in
    0) ;;
    3) not_stated="${not_stated:+$not_stated and }the base's" ;;
    *)
        echo "[same-bits] the base ($(git rev-parse --short "$BASE_SHA")) could not run this checkout's runner" >&2
        echo "            (scripts/same_bits_run.py). If the runner or its settings changed here, that" >&2
        echo "            change goes into a pull request of its own, merged first: the gate compares" >&2
        echo "            two sides run the same way." >&2
        exit 2 ;;
esac

PYTHONPATH="$REPO/src" "$PY" -m nebula3d.validation same-bits "$WORK/base" "$WORK/head" \
    | tee "$WORK/report.txt"
status=${PIPESTATUS[0]}
if [ "$status" -ne 0 ] || [ -n "$not_stated" ]; then
    keep=1
fi
case "$status" in
    0) ;;
    1) echo "[same-bits] FAILED: the base (A) and the head (B) differ" >&2 ;;
    *) echo "[same-bits] FAILED: the comparison could not be completed (could not compare, or nothing compared: above)" >&2 ;;
esac
if [ -n "$not_stated" ]; then
    echo "[same-bits] FAILED: $not_stated runs did not write the files the runner states (above)" >&2
    exit 2
fi
case "$status" in
    0)
        # "IDENTICAL" only when no bit moved; with changes the stages'
        # calculation numbers declare, the verdict says so, and so does this.
        if grep -q '^DECLARED' "$WORK/report.txt"; then
            echo "[same-bits] passed with declared changes (above): no bit moved but where a raised calculation number, or a stage that moved before, declares it; not identical"
        else
            echo "[same-bits] passed: the head's outputs are the base's, bit for bit"
        fi
        exit 0 ;;
    1) exit 1 ;;
    *) exit 2 ;;
esac
