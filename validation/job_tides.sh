#!/bin/bash
#SBATCH --job-name=gogval_tides
#SBATCH --partition=main
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=32
#SBATCH --mem=64G
#SBATCH --time=02:00:00
#SBATCH --output=logs/tides.%j.log
#SBATCH --error=logs/tides.%j.log
#
# Harmonic analysis of the modelled sea level at every grid point.
#
# One utide fit takes about 19 ms, and the grid holds roughly 233 000 wet
# columns, so the serial cost is about 75 minutes.  Spread over 32 cores it
# is a few minutes; the memory is for holding the 3-hourly zeta series for
# the whole grid (304 x 402 x 690 float32, about 340 MB) plus per-worker
# copies.
#
#   cd validation && sbatch job_tides.sh
#   cd validation && sbatch job_tides.sh --subsample 4    # quick look
#
set -euo pipefail

cd "$SLURM_SUBMIT_DIR"
mkdir -p logs

REPO_ROOT="$(cd .. && pwd)"
# shellcheck disable=SC1091
source "${REPO_ROOT}/bash_scripts/site.conf"
# shellcheck disable=SC1090
source "${CONDA_SH:-$HOME/miniforge3/etc/profile.d/conda.sh}"
conda activate "${CONDA_ENV:-guinea2}"

# utide calls into BLAS; letting every worker start its own thread pool
# oversubscribes the node and makes the fit slower, not faster.
export OMP_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export MKL_NUM_THREADS=1

echo "host      : $(hostname)"
echo "job       : ${SLURM_JOB_ID}"
echo "cores     : ${SLURM_CPUS_PER_TASK}"
echo "started   : $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo

python run_tides.py --workers "${SLURM_CPUS_PER_TASK}" "$@"
rc=$?

echo
echo "finished  : $(date -u +%Y-%m-%dT%H:%M:%SZ)  exit=${rc}"
exit $rc
