#!/bin/bash
#SBATCH --job-name=gogval_nb
#SBATCH --partition=main
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=96G
#SBATCH --time=04:00:00
#SBATCH --output=logs/notebook.%j.log
#SBATCH --error=logs/notebook.%j.log
#
# Execute validate_run.ipynb end to end and save the copy with outputs.
#
# The memory is for the regridding step: building bilinear weights from the
# 0.01 degree MUR grid onto the 690 x 402 model grid is the largest single
# allocation in the notebook.
#
#   cd validation && sbatch job_notebook.sh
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

# MPLBACKEND is deliberately NOT set: forcing Agg suppresses the inline
# figure formatter, and the executed notebook comes back with its figures
# missing.  The notebook selects the inline backend itself in its first cell.
export OMP_NUM_THREADS=${SLURM_CPUS_PER_TASK}

echo "host      : $(hostname)"
echo "job       : ${SLURM_JOB_ID}"
echo "started   : $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo

jupyter nbconvert \
    --to notebook \
    --execute \
    --ExecutePreprocessor.timeout=5400 \
    --ExecutePreprocessor.kernel_name=python3 \
    --output validate_run.ipynb \
    --output-dir . \
    validate_run.ipynb
rc=$?

echo
echo "finished  : $(date -u +%Y-%m-%dT%H:%M:%SZ)  exit=${rc}"
exit $rc
