#!/bin/bash
#SBATCH --job-name=gogval_obs
#SBATCH --partition=main
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G
#SBATCH --time=08:00:00
#SBATCH --output=logs/obs.%j.log
#SBATCH --error=logs/obs.%j.log
#
# Populate the observation cache for the run named in gogval/config.py.
#
# Downloads are I/O-bound, not CPU-bound: the 8 cores are for the thread
# pool that reads byte ranges out of the global PO.DAAC granules in
# parallel, and for decompressing NetCDF.  Eight hours is generous; a cold
# cache takes roughly one to two.
#
#   cd validation && sbatch job_download_obs.sh
#   cd validation && sbatch job_download_obs.sh --only sst sss
#
set -euo pipefail

# Submit from the validation/ directory; Slurm starts the job there.
cd "$SLURM_SUBMIT_DIR"
mkdir -p logs

REPO_ROOT="$(cd .. && pwd)"
# shellcheck disable=SC1091
source "${REPO_ROOT}/bash_scripts/site.conf"
# shellcheck disable=SC1090
source "${CONDA_SH:-$HOME/miniforge3/etc/profile.d/conda.sh}"
conda activate "${CONDA_ENV:-guinea2}"

echo "host      : $(hostname)"
echo "job       : ${SLURM_JOB_ID}"
echo "env       : ${CONDA_ENV:-guinea2}"
echo "started   : $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo

python download_obs.py "$@"
rc=$?

echo
echo "finished  : $(date -u +%Y-%m-%dT%H:%M:%SZ)  exit=${rc}"
exit $rc
