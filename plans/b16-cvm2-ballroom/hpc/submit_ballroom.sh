#!/bin/bash
# Print, and with --go submit, the ballroom job chain (FDS+Evac 6.7.7 steps):
#   A init (evac only, 1 process) -> B fire (fire meshes, writes .fed)
#   -> C mc01..mcNN (evac only, 1 process each, EVACUATION_MC_MODE)
# Each step starts only if the previous one ended OK (afterok); a job that
# fails its own check (see run_ballroom.sbatch) exits non-zero, so the rest
# is cancelled. Without --go nothing is submitted. Run from JURECA after
# `jutil env activate -p cias-7`.
#
#   bash submit_ballroom.sh --init-deck A.fds --fire-deck B.fds --mc-deck C.fds \
#        --nmpi <fire meshes> [--repeats 10] [--wall-init HH:MM:SS] \
#        [--wall-fire HH:MM:SS] [--wall-mc HH:MM:SS] [--partition NAME] [--go]
# The decks differ only in the step flag (EVACUATION_INITIALIZATION,
# EVACUATION_WRITE_FED, EVACUATION_MC_MODE) and must share one CHID.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INIT=""; FIRE=""; MC=""; NMPI=""; REPEATS=10; GO=0; PART=""
WALL_INIT="04:00:00"; WALL_FIRE="24:00:00"; WALL_MC="12:00:00"   # starting guesses, adjust
usage() { sed -n '2,14p' "$0"; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --init-deck) INIT="${2:?}"; shift 2;;
    --fire-deck) FIRE="${2:?}"; shift 2;;
    --mc-deck) MC="${2:?}"; shift 2;;
    --nmpi) NMPI="${2:?}"; shift 2;;
    --repeats) REPEATS="${2:?}"; shift 2;;
    --partition) PART="${2:?}"; shift 2;;
    --wall-init) WALL_INIT="${2:?}"; shift 2;;
    --wall-fire) WALL_FIRE="${2:?}"; shift 2;;
    --wall-mc) WALL_MC="${2:?}"; shift 2;;
    --go) GO=1; shift;;
    *) usage;;
  esac
done
for v in INIT FIRE MC NMPI; do
  [ -n "${!v}" ] || { echo "FAIL: missing option for $v" >&2; usage; }
done
for f in "$INIT" "$FIRE" "$MC"; do
  [ -f "$f" ] || { echo "FAIL: no such deck: $f" >&2; exit 1; }
done
[ "$REPEATS" -ge 1 ] || { echo "FAIL: --repeats must be >= 1" >&2; exit 1; }
# shellcheck source=fds677_common.sh
. "$HERE/fds677_common.sh"
need_flag() { misc_flag "$1" "$2" || { echo "FAIL: $1 lacks $2=.TRUE. in &MISC" >&2; exit 1; }; }
need_flag "$INIT" EVACUATION_INITIALIZATION
need_flag "$FIRE" EVACUATION_WRITE_FED
need_flag "$MC" EVACUATION_MC_MODE
chid() { grep -io "CHID *= *'[^']*'" "$1" | head -1; }
[ "$(chid "$INIT")" = "$(chid "$FIRE")" ] && [ "$(chid "$FIRE")" = "$(chid "$MC")" ] \
  || { echo "FAIL: the three decks must share one CHID" >&2; exit 1; }
[ -n "${PROJECT:-}" ] || { echo "FAIL: \$PROJECT empty; run jutil env activate -p cias-7" >&2; exit 1; }
INIT="$(realpath "$INIT")"; FIRE="$(realpath "$FIRE")"; MC="$(realpath "$MC")"
PARTARG=()
[ -z "$PART" ] || PARTARG=(-p "$PART")

submit() {   # submit <dep-jobid|""> <nmpi> <wall> <deck> <label> [from]; prints the job id
  local dep="$1" nmpi="$2" wall="$3" deck="$4" label="$5" from="${6:-}"
  local cmd=(sbatch --parsable --account=ias-7 "${PARTARG[@]}" -n "$nmpi" -t "$wall"
             --export="ALL,HPC_DIR=$HERE" --job-name="bw-$label")
  [ -z "$dep" ] || cmd+=(--dependency="afterok:$dep" --kill-on-invalid-dep=yes)
  cmd+=("$HERE/run_ballroom.sbatch" "$deck" "$nmpi" "$label")
  [ -z "$from" ] || cmd+=("$from")
  if [ "$GO" -eq 0 ]; then
    echo "WOULD RUN: ${cmd[*]}" >&2
    echo "DRY-$label"
    return
  fi
  "${cmd[@]}"
}

[ "$GO" -eq 1 ] || echo "Dry run: nothing is submitted. Add --go only after the maintainer's explicit go-ahead." >&2
JA=$(submit "" 1 "$WALL_INIT" "$INIT" init)
JB=$(submit "$JA" "$NMPI" "$WALL_FIRE" "$FIRE" fire init)
for i in $(seq 1 "$REPEATS"); do
  submit "$JB" 1 "$WALL_MC" "$MC" "$(printf 'mc%02d' "$i")" fire >/dev/null
done
if [ "$GO" -eq 1 ]; then
  echo "Submitted: init=$JA fire=$JB mc01..mc$(printf '%02d' "$REPEATS") (afterok fire). Check: squeue -u \$USER"
fi
