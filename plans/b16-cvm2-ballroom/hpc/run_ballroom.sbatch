#!/bin/bash
# Run one C/VM2 ballroom deck with FDS 6.7.7. Submit via submit_ballroom.sh
# (or by hand, see transfer.md). Arguments:
#   $1 DECK    path to the .fds deck
#   $2 NMPI    MPI processes. Step A (EVACUATION_INITIALIZATION) and step C
#              (EVACUATION_MC_MODE) are evacuation-only: 1. Step B
#              (EVACUATION_WRITE_FED, the fire run): number of FIRE meshes.
#   $3 LABEL   run directory name under $RUNS_BASE: init, fire, mc01, mc02, ...
#   $4 FROM    LABEL of the finished predecessor: B needs A, C needs B. Its
#              evacuation files (.xyz, .eff, .fed) are copied into the new run
#              directory first (without slice, boundary and output files), so
#              the predecessor is never modified.
# Step is read from the deck flags. Output names differ per step (A: CHID_evac.*,
# B: CHID.*, C: CHID_evmc.*); all three steps need the same CHID.
# Wall time is chosen on the command line (-t HH:MM:SS): the evacuation part
# may take hours. --ntasks must equal NMPI (-n NMPI).
# Partition: TO CONFIRM with `sinfo`; override with sbatch -p <name>.
#SBATCH --job-name=cvm2-ballroom
#SBATCH --account=ias-7
#SBATCH --partition=dc-cpu
#SBATCH --nodes=1
#SBATCH --output=ballroom-%j.log
set -euo pipefail
HPC_DIR="${HPC_DIR:-$SLURM_SUBMIT_DIR}"
[ -f "$HPC_DIR/fds677_common.sh" ] || { echo "FAIL: fds677_common.sh not in $HPC_DIR (submit from the hpc dir or set HPC_DIR)" >&2; exit 1; }
# shellcheck source=fds677_common.sh
. "$HPC_DIR/fds677_common.sh"

DECK="${1:?usage: sbatch -n NMPI -t HH:MM:SS run_ballroom.sbatch DECK NMPI LABEL [FROM]}"
NMPI="${2:?NMPI missing}"
LABEL="${3:?LABEL missing}"
FROM="${4:-}"
[ -f "$DECK" ] || die "deck not found: $DECK"
require_project
[ "$NMPI" -eq "${SLURM_NTASKS:-0}" ] || die "NMPI=$NMPI but --ntasks=${SLURM_NTASKS:-unset}; submit with sbatch -n $NMPI"
[ -x "$FDS_BIN" ] || die "binary missing: $FDS_BIN (run setup_fds677_jsc.sh)"
[ -f "$FDS_MANIFEST" ] || die "build manifest missing: $FDS_MANIFEST"
BIN_SHA="$(sha256_of "$FDS_BIN")"
[ "$BIN_SHA" = "$(sed -n 's/^binary sha256: //p' "$FDS_MANIFEST")" ] || die "binary differs from the build manifest"
load_toolchain
export OMP_NUM_THREADS=1

CHID="$(chid_of "$DECK")"
# Step and output names measured in the 6.7.7 smoke tests.
SUFFIX=""; PREV_OUT=""
if misc_flag "$DECK" EVACUATION_INITIALIZATION; then SUFFIX="_evac"
elif misc_flag "$DECK" EVACUATION_MC_MODE; then SUFFIX="_evmc"; PREV_OUT="$CHID.out"
elif misc_flag "$DECK" EVACUATION_WRITE_FED; then PREV_OUT="${CHID}_evac.out"
else die "$DECK sets none in &MISC of EVACUATION_INITIALIZATION, EVACUATION_WRITE_FED, EVACUATION_MC_MODE"
fi
OUT="$CHID$SUFFIX.out"
[ -z "$PREV_OUT" ] || [ -n "$FROM" ] || die "$DECK needs a predecessor: pass FROM"
[ -n "$PREV_OUT" ] || [ -z "$FROM" ] || die "$DECK is step A and takes no FROM"
DIR="$RUNS_BASE/$LABEL"
REC="$DIR/run_record"
[ ! -e "$DIR/$OUT" ] || die "$DIR already holds $OUT; choose a new LABEL (never overwrite a run)"
mkdir -p "$REC"

if [ -n "$FROM" ]; then
  SRC="$RUNS_BASE/$FROM"
  [ -f "$SRC/$PREV_OUT" ] || die "$SRC has no $PREV_OUT; the predecessor must be finished first"
  grep -q 'STOP: FDS completed successfully' "$SRC/$PREV_OUT" || die "$SRC is not a successful run"
  # Evacuation files (.xyz, .eff, .fed) and the fire .smv are inputs of the
  # next step (MC mode opens CHID.smv); slice, boundary and result files are
  # not copied.
  rsync -a --exclude='run_record' --exclude='*.sf' --exclude='*.bf' --exclude='*.s3d' \
        --exclude='*.prt5' --exclude='*.out' --exclude='*_evac.csv' --exclude='*_evmc.csv' \
        --exclude='*.fds' --exclude='*.log' --exclude='*.stdout' "$SRC/" "$DIR/"
fi
cp "$DECK" "$DIR/"
cp "$FDS_MANIFEST" "$REC/build_manifest.txt"
cp "$0" "$REC/job_script.sbatch"
cp "$HPC_DIR/fds677_common.sh" "$REC/fds677_common.sh"

record_end() {
  local rc=$?
  {
    echo "end: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "script exit status: $rc"
  } >> "$REC/run_record.txt"
}
trap record_end EXIT
{
  echo "job id: $SLURM_JOB_ID"
  echo "label: $LABEL  from: ${FROM:-none}"
  echo "deck: $DECK"
  echo "deck sha256: $(sha256_of "$DECK")"
  echo "binary: $FDS_BIN"
  echo "binary sha256: $BIN_SHA"
  echo "mpi processes: $NMPI"
  echo "node list: $SLURM_JOB_NODELIST"
  echo "start: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$REC/run_record.txt"

cd "$DIR"
rc=0
srun -n "$NMPI" ${SRUN_MPI:+--mpi="$SRUN_MPI"} "$FDS_BIN" "$(basename "$DECK")" > fds.stdout 2>&1 || rc=$?
echo "srun exit status: $rc" | tee -a "$REC/run_record.txt"
[ "$rc" -eq 0 ] || die "srun failed (rc=$rc); see $DIR/fds.stdout"
if judge_run "$DIR" "$CHID" "$DIR/fds.stdout" "$SUFFIX"; then
  echo "verdict: OK (STOP line found, no instability)" | tee -a "$REC/run_record.txt"
else
  echo "verdict: FAILED" | tee -a "$REC/run_record.txt"
  die "run judged failed; see $DIR/$OUT"
fi
