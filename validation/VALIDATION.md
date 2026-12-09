# Validating a Gulf of Guinea run

This folder compares a finished ROMS run against independent observations and
reports how well it did, using three standard measures — correlation, RMS
error and bias — plus a comparison of the modelled and observed tides.

It is written to be run by someone who did not build it. Every step below has
the exact command, a way to check it worked, and the mistake people usually
make. If something fails, [section 10](#10-when-something-goes-wrong) lists
every failure we actually hit while building this, and what each one means.

**Companion document:** [WORKFLOW.md](../WORKFLOW.md) explains how to *produce*
a run. This document assumes you already have one.

---

## Contents

1. [What this does, and what it cannot do](#1-what-this-does-and-what-it-cannot-do)
2. [What it costs: disk, internet, time](#2-what-it-costs-disk-internet-time)
3. [Step 1 — Accounts and credentials](#3-step-1--accounts-and-credentials)
4. [Step 2 — Install the extra packages](#4-step-2--install-the-extra-packages)
5. [Step 3 — Point it at your run](#5-step-3--point-it-at-your-run)
6. [Step 4 — Download the observations](#6-step-4--download-the-observations)
7. [Step 5 — Analyse the tides](#7-step-5--analyse-the-tides)
8. [Step 6 — Run the notebook](#8-step-6--run-the-notebook)
9. [What you get](#9-what-you-get)
10. [When something goes wrong](#10-when-something-goes-wrong)
11. [What the numbers mean](#11-what-the-numbers-mean)
12. [Every decision, and what it costs](#12-every-decision-and-what-it-costs)
13. [Reference: every file in this folder](#13-reference-every-file-in-this-folder)

---

## 1. What this does, and what it cannot do

### What it does

It takes one finished forecast cycle and asks four questions, each against
observations the model never saw:

| Question | Compared against |
|---|---|
| Is the sea surface at the right temperature? | OSTIA, MUR and REMSS satellite analyses |
| Is it the right salinity? | MULTIOBS L4, SMAP RSS and SMAP JPL |
| Is sea level varying correctly? | DUACS gridded maps and along-track altimetry |
| Is the subsurface structure right? | Argo floats and a gridded in-situ analysis |
| Is the tide right? | Six UHSLC tide gauges |

For each it produces maps showing *where* the model is wrong, time series
showing *when*, and tables showing *in which dynamic region*.

### What it cannot do

Read this before quoting any number from it.

- **A skill score compares two imperfect estimates.** Every satellite product
  is itself an analysis with its own error. Where the model–observation
  difference is comparable to the product's stated uncertainty, the
  comparison resolves nothing — it is not evidence the model is right.
- **It does not validate against the data that forced the run.** The ocean
  boundary and initial conditions come from the Copernicus global analysis.
  Comparing against that same product measures downscaling fidelity, not
  forecast skill, so it is deliberately not done here.
- **A one-month run cannot show drift.** A bias that is flat over 38 days
  cannot be distinguished from a slow drift that has not developed yet.
- **A one-month run cannot resolve every tide.** S2/K2 and K1/P1 need 183
  days to separate. See [section 11](#11-what-the-numbers-mean).
- **Nothing here tests currents, mixed-layer depth or the diurnal cycle.**

### Not an independent check

One thing to be careful about if you add comparisons of your own: the ocean
initial, boundary and climatology files all come from the Copernicus global
analysis. If you compare the model's sea surface height with that same
product you will get a very high correlation, and it will mean only that the
downscaling worked. Independent sea-level validation needs altimetry or tide
gauges, which is what this folder uses.

---

## 2. What it costs: disk, internet, time

Measured on Amarel in December 2026, for a 38-day run.

### Disk

| What | Size |
|---|---|
| Observation cache, total | **865 MB** |
| — in-situ catalogue index | 295 MB |
| — SST (MUR, OSTIA, REMSS; MUR is most of it) | 241 MB |
| — regridding weights (built by the notebook) | 119 MB |
| — tide-gauge records | 78 MB |
| — in-situ objective analysis and Argo profiles | 70 MB |
| — sea level (DUACS L4 and along-track) | 43 MB |
| — sea surface salinity | 23 MB |
| Results (figures and tables) | about 10 MB |
| Executed notebook | about 5 MB |

The cache lives **outside the git repository** by design — by default in
`validation_data/`, a sibling of your checkout, so a fresh clone needs no
configuration. Override it with `GOGVAL_OBS_ROOT`. Never commit it.

The run you are validating is not copied — it is read in place, so the 41 GB
of model output stays where it is.

### Time

| Step | Cold cache | Warm cache |
|---|---|---|
| Download observations | **32 min** | seconds (everything is skipped) |
| Tidal harmonic analysis | **9 min** | 9 min (always recomputed) |
| Notebook, start to finish | **7 min** | 7 min |

The download is dominated by one product: MUR SST is distributed as 721 MB
global daily files, and reading a regional subset out of 42 of them takes
about 23 minutes on its own. Everything else together takes under 10 minutes.

### Internet

About 865 MB lands on disk. The volume actually transferred is somewhat
higher: the PO.DAAC products are read lazily out of global granules over
HTTP, and the byte ranges fetched do not align exactly with the regional
subset kept. Downloads happen on a compute node, which has outbound internet
on Amarel.

---

## 3. Step 1 — Accounts and credentials

Two free accounts. Both are also needed by the main pipeline, so you may
already have the first.

### 3.1 Copernicus Marine

Register at <https://data.marine.copernicus.eu>, then once:

```bash
conda activate guinea2
copernicusmarine login
```

**Check it worked:**

```bash
ls -la ~/.copernicusmarine/
```

You should see a file called `.copernicusmarine-credentials`. It is a hidden
file, so plain `ls` will show an empty directory — use `ls -la`.

### 3.2 NASA Earthdata

Needed only for the three PO.DAAC products (MUR, REMSS, SMAP). If you skip
this, everything else still runs — see
[section 6.3](#63-running-without-earthdata).

1. Register at <https://urs.earthdata.nasa.gov>.
2. In your profile, under **Applications → Authorized Apps**, authorize
   `podaac-cloud` ("PO.DAAC Data Subscriber").
3. Create `~/.netrc` on the cluster:

```bash
cd ~
nano .netrc
```

with these three lines, substituting your own username and password:

```
machine urs.earthdata.nasa.gov
login YOUR_EARTHDATA_USERNAME
password YOUR_EARTHDATA_PASSWORD
```

Save with `Ctrl-O`, `Enter`, `Ctrl-X`, then lock the permissions:

```bash
chmod 600 ~/.netrc
```

**Check it worked:**

```bash
conda activate guinea2
python -c "import earthaccess; print(earthaccess.login(strategy='netrc').authenticated)"
```

prints `True`.

> **Handle this file carefully.** It contains your password in plain text.
> `chmod 600` matters on a shared cluster. Never `cat` it, never paste its
> contents into a terminal you are sharing, a ticket, a chat window or an AI
> assistant, and never commit it. If you need to check which service it is
> configured for, use `grep '^machine' ~/.netrc`, which prints only the
> hostname. If the password is ever exposed, change it at
> `urs.earthdata.nasa.gov` and rewrite the file.

**Common mistake:** a password containing a space or a `#` must be quoted on
the `password` line.

---

## 4. Step 2 — Install the extra packages

The validation needs five packages the forecast pipeline does not. Install
them into the same conda environment the pipeline uses (`guinea2` by
default — whatever `CONDA_ENV` in `bash_scripts/site.conf` says):

```bash
source "$HOME/miniforge3/etc/profile.d/conda.sh"
conda activate guinea2
python -m pip install utide gsw cmocean earthaccess nbconvert
```

| Package | What it is for |
|---|---|
| `utide` | Tidal harmonic analysis — the maintained Python successor to T_TIDE |
| `gsw` | TEOS-10 seawater routines, used to convert pressure to depth |
| `cmocean` | Oceanographic colour maps |
| `earthaccess` | NASA Earthdata authentication and lazy file access |
| `nbconvert` | Executing the notebook from a batch job |

### One pin you must apply

Installing `earthaccess` pulls in a version of `h5py` built against HDF5 2.0,
while the conda environment has HDF5 1.14. That mismatch breaks **every**
NetCDF write that goes through the `h5netcdf` engine, with an unhelpful
error. Pin it back:

```bash
python -m pip install --no-cache-dir "h5py==3.14.0"
```

**Check it worked:**

```bash
python - <<'EOF'
import h5py, xarray as xr, numpy as np, tempfile
print("h5py", h5py.__version__, "built against HDF5", h5py.version.hdf5_version)
ds = xr.Dataset({"a": ("x", np.arange(5.0))})
for eng in ("netcdf4", "h5netcdf"):
    fn = tempfile.mktemp(suffix=".nc")
    ds.to_netcdf(fn, engine=eng)
    print(f"  {eng}: OK")
EOF
```

The HDF5 version printed must match the one the environment actually has
(1.14.6 here), and both engines must say `OK`.

### Versions this was built and tested with

| Package | Version |
|---|---|
| python | 3.11 |
| xarray | 2026.9.0 |
| xesmf | 0.9.2 |
| xroms | 0.6.2 |
| copernicusmarine | 2.5.0 |
| utide | 0.4.0 |
| gsw | 3.6.23 |
| cmocean | 3.0.3 |
| earthaccess | 0.17.0 |
| h5py | 3.14.0 (HDF5 1.14.6) |
| nbconvert | 7.17.2 |

The notebook prints its own version table when it runs, so the executed copy
always records what produced it.

---

## 5. Step 3 — Point it at your run

**Usually you do not have to.** `gogval/config.py` reads the repository's own
`bash_scripts/site.conf` — the same file the forecast pipeline reads — and
then picks the most recent cycle folder under `$DATA_ROOT/out/forecast/`
whose owner suffix matches yours. Nothing is hard-coded to an account, so a
fresh clone works as it stands.

To validate a *different* cycle, set one environment variable:

```bash
# by start date — the folder is <tag><OUTPUT_SUFFIX>
export GOGVAL_RUN_TAG=20261029

# or name the folder outright, e.g. to look at a colleague's run
export GOGVAL_RUN=/path/to/out/forecast/20261029_someone
```

Or, inside the notebook:

```python
from gogval import config
config.RUN = config.find_run(tag="20261029")
```

To see what is available:

```python
from gogval import config
for p in config.list_runs(mine_only=False):
    print(p.name)
```

Every path is resolved, with an environment variable of the same name taking
precedence over `site.conf`:

| Setting | Where it comes from | Override with |
|---|---|---|
| `DATA_ROOT` | `bash_scripts/site.conf` | `DATA_ROOT` |
| `OUTPUT_SUFFIX` | `bash_scripts/site.conf` (`_$USER`) | `OUTPUT_SUFFIX` |
| `GRID_FILE` | `site.conf`, else `$DATA_ROOT/data/imp_files/` | `GRID_FILE` |
| Observation cache | sibling of the repo, `validation_data/` | `GOGVAL_OBS_ROOT` |
| Results | `validation/results/` | `GOGVAL_OUT_ROOT` |
| Which run | newest cycle folder that is yours | `GOGVAL_RUN_TAG`, `GOGVAL_RUN` |

The run window is derived too: the start date is the folder's date stamp and
the length is the number of daily-mean files, since the pipeline writes one
`avg_` record per day. The notebook checks that against the files' own time
axis and reports both, so a mismatch is visible rather than silent.

`sbatch` passes your environment to the job, so exporting the variable before
submitting is enough:

```bash
export GOGVAL_RUN_TAG=20261029
sbatch job_download_obs.sh
sbatch job_tides.sh
sbatch job_notebook.sh
```

> **The default is the newest cycle, which may not be the one you mean.**
> A five-day forecast cycle run yesterday will be picked ahead of last
> month's 38-day hindcast. The numbers quoted in this document and in the
> notebook's prose come from the cycle starting **2026-10-29**; set
> `GOGVAL_RUN_TAG=20261029` to reproduce them. Section 2 of the notebook
> always prints what it actually resolved — read it before trusting a figure.

### Executed notebooks are results, not source

`validate_run.ipynb` is kept **free of outputs** in the repository. An
executed notebook embeds absolute paths, a home directory and a conda prefix
in its output, none of which belong in a public repo.

`job_notebook.sh` therefore writes its executed copy to
`results/validate_run_<tag>.ipynb` and leaves the source file untouched. That
copy has every figure and table in it and is the one to read or share.

If you run the notebook interactively and want to commit it afterwards, clear
the outputs first:

```bash
jupyter nbconvert --clear-output --inplace validate_run.ipynb
```

**Check it worked:**

```bash
cd validation
python - <<'EOF'
from gogval import config, model
print("folder :", config.RUN.folder, config.RUN.folder.exists())
for kind in ("avg", "his", "qck"):
    print(f"  {kind}_: {len(config.RUN.files(kind))} files")
print("window :", *model.run_window())
EOF
```

You should see a non-zero count for all three streams, and a window matching
the run you intended. The window is read from the files themselves, not from
the folder name — if it disagrees with what you expected, stop and find out
why before going further.

**Common mistake:** pointing at a folder that exists but belongs to a
different user's run of the same date. The output *folder* carries the user
suffix; the files inside do not. Check the folder name, not the filenames.

---

## 6. Step 4 — Download the observations

### 6.1 The normal way: one job

```bash
cd validation
sbatch job_download_obs.sh
```

That requests 8 cores, 32 GB and 8 hours on the `main` partition, and writes
`logs/obs.<jobid>.log`. It takes about 32 minutes on a cold cache.

**Check it worked:**

```bash
sed -n '/=== inventory ===/,$p' logs/obs.*.log
```

The inventory table at the end lists every product, whether it is present,
its size, and the dates it covers. The summary line below it names anything
that failed. All eleven products should say `True`.

### 6.2 Doing less, or doing it again

```bash
# one variable group at a time
sbatch job_download_obs.sh --only sst
sbatch job_download_obs.sh --only sss ssh

# force a re-download of one product
sbatch job_download_obs.sh --only sst --force mur

# no cluster: run it directly (slow, but it works)
python download_obs.py --only ssh
```

Every step skips a product that is already cached, so re-running the whole
job after a partial failure costs nothing for the parts that succeeded.

### 6.3 Running without Earthdata

```bash
sbatch job_download_obs.sh --skip-podaac
```

This drops MUR, REMSS and both SMAP products. You keep OSTIA for SST,
MULTIOBS for SSS, and everything for sea level, profiles and tides. The
notebook detects what is missing and says so in its output rather than
silently leaving a gap.

### 6.4 What gets downloaded

| Product | Source | What it is |
|---|---|---|
| `ostia` | Copernicus Marine | Foundation SST, daily, 0.05° |
| `mur` | NASA PO.DAAC | Foundation SST, daily, 0.01° |
| `remss` | NASA PO.DAAC | Microwave + infrared SST, daily, 0.09° |
| `multiobs_sss` | Copernicus Marine | Surface salinity, daily, 0.125° |
| `smap_rss`, `smap_jpl` | NASA PO.DAAC | SMAP salinity, 8-day running mean |
| `duacs_l4` | Copernicus Marine | Gridded sea level anomaly, daily |
| `duacs_l3` | Copernicus Marine | Along-track sea level, 7 missions |
| `insitu_oa` | Copernicus Marine | Monthly T/S objective analysis |
| `insitu_profiles` | Copernicus Marine | Individual Argo/CTD profiles |
| `uhslc` | Univ. of Hawaii | Hourly tide-gauge records |

Each carries its own uncertainty field where the provider supplies one, and
the notebook compares the model–observation difference against it.

---

## 7. Step 5 — Analyse the tides

```bash
cd validation
sbatch job_tides.sh
```

32 cores, 64 GB, 2 hours requested; takes about 9 minutes. It fits tidal
harmonic constants at **every wet model grid point** — 233,065 of them — and
at each tide gauge, and writes three files into the cache:

- `tides/model_constants_<tag>.nc` — amplitude and phase per constituent, on the grid
- `tides/gauge_constants_<tag>.csv` — the same for each gauge
- `tides/record_length_control_<tag>.csv` — see below

**Check it worked:**

```bash
tail -40 logs/tides.*.log
```

You should see the Rayleigh table, `grid fit done in …`, a line per
constituent giving median and maximum amplitude, and the control summary.
For this domain M2 should have a median amplitude near 0.39 m; a median of
zero or NaN means the fit failed.

### The control, and why it is there

The log ends with a table like this:

```
constituent  K2,P1 inferred  no inference
         M2        0.004440      0.004593
         S2        0.010668      0.032692
         K1        0.004673      0.019322
```

This is produced with **no model involved at all**. Each gauge's constants
are fitted twice — once to its full multi-decade record, and once to a window
the same length as your run — and the difference is what a short record costs
by itself. It does two jobs:

1. It justifies inferring K2 and P1 (the error in S2 falls threefold).
2. It is the floor below which a model–gauge difference means nothing.

Quicker options:

```bash
sbatch job_tides.sh --subsample 4    # every 4th grid point, for a fast look
sbatch job_tides.sh --skip-gauges    # model only
```

---

## 8. Step 6 — Run the notebook

### On the cluster

```bash
cd validation
sbatch job_notebook.sh
```

8 cores, 96 GB, 4 hours requested; takes about 7 minutes. It executes
`validate_run.ipynb` in place, so the file on disk afterwards is the executed
copy with every figure and table in it.

**Check it worked:**

```bash
grep -c 'An error occurred' logs/notebook.*.log   # must print 0
ls -lh results/validate_run_*.ipynb               # about 5 MB, not 60 kB
```

A 60 kB executed copy means the figures did not embed — see
[section 10](#10-when-something-goes-wrong). The source `validate_run.ipynb`
is *supposed* to be about 65 kB: it carries no outputs.

### Interactively

```bash
conda activate guinea2
cd validation
jupyter lab validate_run.ipynb
```

Run the cells in order. The expensive parts (observation download, grid-wide
tidal fit) are already done and cached, so the notebook itself is quick.

**Common mistake:** running the notebook before steps 4 and 5. It will run,
but with no observations it has nothing to compare against, and the inventory
table at the top will show every product as missing.

---

## 9. What you get

Thirty files under `results/`, plus the executed notebook.

### Figures

| File | Shows |
|---|---|
| `domain_regions.png` | The grid, bathymetry and the dynamic regions |
| `sst/skill_maps_ostia.png` | Bias, RMSE and correlation maps for SST |
| `sst/bias_series_ostia.png` | How the SST bias evolves through the run, by region |
| `sss/skill_maps_multiobs.png` | The same for salinity |
| `ssh/skill_maps_duacs_l4.png` | Variability ratio, RMSE and correlation for sea level |
| `ssh/along_track.png` | Model minus altimeter along each satellite pass |
| `ts/temperature_profile_skill.png` | Temperature bias and RMSE against depth |
| `ts/salinity_profile_skill.png` | The same for salinity |
| `ts/cast_positions.png` | Where the in-situ casts were |
| `tides/constants_scatter.png` | Model vs observed tidal amplitude and phase |
| `tides/cotidal_M2_S2.png` | Co-amplitude and co-phase charts |
| `tides/M2_highpass.png` | M2 amplitude, raw and spatially high-passed |
| `taylor_diagram.png` | Every product on one diagram |

### Tables

| File | Contains |
|---|---|
| `skill_master_table.csv` | Every score, for every variable, product and region |
| `rmse_by_region.csv` | RMSE as a region × product matrix |
| `error_vs_uncertainty.csv` | Model–observation difference vs the product's own error |
| `ssh/effective_resolution_test.csv` | Scores with the model smoothed to the product's resolution |
| `ssh/along_track_skill.csv` | Sea-level skill per altimeter mission |
| `ts/*_skill_by_depth.csv` | Profile bias, RMSE and correlation at each depth |
| `tides/summary_by_constituent.csv` | Tidal error against the record-length floor |
| `tides/model_vs_gauges.csv` | Per-station, per-constituent comparison |
| `observation_inventory.csv` | What was downloaded and what it covers |
| `environment.csv` | Package versions that produced the results |

---

## 10. When something goes wrong

Every entry here is a failure we actually hit.

### Installation and environment

| What you see | What it means | Fix |
|---|---|---|
| `ValueError: Not a datatype (not a datatype)` on any NetCDF write | `h5py` built against a different HDF5 than the environment has | `pip install --no-cache-dir "h5py==3.14.0"` ([section 4](#4-step-2--install-the-extra-packages)) |
| `UserWarning: h5py is running against HDF5 1.14.6 when it was built against 2.0.0` | The same problem, before it becomes fatal | As above |
| `Jupyter command 'jupyter-nbconvert' not found` | `nbconvert` not installed in the environment | `pip install nbconvert` |
| `ModuleNotFoundError: No module named 'utide'` | Packages installed into the wrong environment | Check `CONDA_ENV` in `site.conf`, re-activate, reinstall |

### Downloads

| What you see | What it means | Fix |
|---|---|---|
| `no granules for … in the run window` | The product does not cover your dates | Check the product's own date range; reprocessed streams lag months behind real time |
| `401` from Earthdata | Wrong username or password in `~/.netrc` | Rewrite the file; check for an unquoted `#` or space in the password |
| `403` from Earthdata | Account exists but the application is not authorized | Authorize `podaac-cloud` in your Earthdata profile |
| MUR download appears to hang | Normal — 42 global granules of 721 MB each | Give it 25 minutes; watch the log, not the clock |
| `KeyError: The requested dataset … was not found in the catalogue` | Copernicus renamed or retired the dataset | `copernicusmarine describe --contains <keyword>` to find the current ID |

### Tides

| What you see | What it means | Fix |
|---|---|---|
| `LinAlgError: SVD did not converge` | `utide` was given latitude exactly 0 — its nodal corrections have a 1/sin(φ) term | Already handled (`tides.LAT_EPS`); if you call `utide.solve` yourself, nudge the latitude off the equator |
| M2 median amplitude is NaN | The fit failed at every point | Check `qck_` files exist and have more than a handful of records |
| A constituent's phase is wrong by the same amount at every station | Unresolved energy leaking from a nearby constituent | This is why K2 and P1 are inferred — see [section 7](#7-step-5--analyse-the-tides) |

### Notebook

| What you see | What it means | Fix |
|---|---|---|
| Executed notebook is 60 kB, not 5 MB; no figures | `MPLBACKEND=Agg` was set, which suppresses the inline figure formatter | Do not set `MPLBACKEND`; the notebook selects the backend itself |
| `For X (691) and Y (403) … A should have shape (402, 690), not (402, 690, 1)` | A product carries a singleton depth axis that survived regridding | Already handled by `load_obs`; if you add a product, drop its singleton dims |
| `SyntaxError: unexpected character after line continuation character` | A notebook cell contains escaped quotes | Rebuild the cell; use `'''` for docstrings inside generated cells |
| Every product shows as missing | Step 4 has not been run, or `GOGVAL_OBS_ROOT` points elsewhere | Run the download job; check the inventory table |

### Cluster

| What you see | What it means | Fix |
|---|---|---|
| Job sits `PENDING` with `ReqNodeNotAvail, Reserved for maintenance` | A cluster-wide maintenance reservation | `scontrol show reservation`; wait, or pick a window before it |
| Job killed at the walltime | The requested time was too short | Raise `--time` in the job script; the download job is the one that needs hours |
| `squeue` shows nothing but the job did not finish | Failed jobs leave the queue immediately | `sacct -j <jobid>` for the real state |

---

## 11. What the numbers mean

### The three measures

Writing *m* for the model and *o* for the observation, at the same place and
time:

- **Correlation** `r = cov(m,o) / (σm σo)` — does the model vary *together
  with* the observations? Blind to a constant offset: a model can score
  `r = 1` while being uniformly 2 °C too warm.
- **RMS error** `RMSE = sqrt(mean((m-o)²))` — the typical size of the
  difference, in the variable's units. Responds to everything at once, and is
  dominated by the largest differences.
- **Bias** `mean(m-o)` — the mean offset. Positive means the model is too
  warm, too salty, or too high.

Two decompositions separate what those three conflate:

- **Centred RMSE** `sqrt(RMSE² − bias²)` — the error left once the offset is
  removed. A large bias with a small centred RMSE means the physics is right
  and the reference level is wrong.
- **σm/σo** — below 1 the model is too smooth, above 1 too energetic.

### Three conventions that change the numbers

1. **Daily means against daily analyses.** Comparing a daily satellite
   analysis with an instantaneous model snapshot charges the model's own
   sub-daily variability, including the tide, to model error. The `avg_`
   stream is used for all daily comparisons.
2. **Sea level is compared as anomalies.** The altimeter's `sla` is an
   anomaly about a 1993–2012 mean surface referenced to a geoid the model
   knows nothing about; the model's `zeta` is height above its own resting
   surface. Only the variability is comparable, so both have their
   run-window mean removed — which also makes the sea-level **bias zero by
   construction**. A sea-level comparison that skips this is measuring an
   arbitrary constant.
3. **Scores are reported by region.** A domain mean gives a shelf cell full
   of river water the same weight as a quiet open-ocean cell. Eight
   overlapping regions are defined in `gogval/regions.py`: shelf, open ocean,
   equatorial band, Guinea Current, Angola sector, Niger plume, Congo plume,
   and the whole domain.

### Reading `error_vs_uncertainty.csv` correctly

This table compares the model–observation difference with the product's own
stated uncertainty. **The `ratio` column is RMS difference ÷ mean stated
uncertainty — not bias ÷ uncertainty.** The two can differ a lot: in the
2026-10-29 run the SST ratio is 2.04 while bias ÷ uncertainty is 0.86. If
you want to argue a systematic offset is real, the ratio column is not the
statistic that does it; agreement between independent products is.

`frac_exceeding_1sigma` would be about 0.32 for a perfect model and a
correctly calibrated error estimate.

### What a 38-day record can resolve, for tides

Two constituents separate only if the record is longer than their synodic
period:

| Pair | Needs | 38 days |
|---|---|---|
| M2 / S2 | 14.8 days | resolved |
| K1 / O1 | 13.7 days | resolved |
| M2 / N2 | 27.6 days | resolved |
| S2 / K2 | 182.6 days | **not resolved** |
| K1 / P1 | 182.6 days | **not resolved** |

K2 and P1 are therefore *inferred* from S2 and K1 using the equilibrium
amplitude ratios, not measured. Their values carry no information from your
run. Separately, the `qck_` stream is 3-hourly, so its Nyquist period is 6
hours: M4 (6.21 h) and MS4 (6.10 h) sit just outside it and are indicative
only.

Always read the tidal result next to the record-length floor in
`tides/summary_by_constituent.csv`. A constituent whose
`difference_over_floor` is near or below 1 should not be interpreted.

---

## 12. Every decision, and what it costs

A validation is a pile of judgement calls, and a number is only as good as
the ones behind it. Each decision below is stated with what was chosen, what
the alternative was, and what the choice costs you. If you disagree with
one, the place to change it is named.

### 12.1 Matching the observation's footprint in space

**Decided:** whichever field is finer is **area-averaged onto the coarser
one**, by first-order conservative remapping, and the scores are computed on
that coarser grid. Nothing is ever interpolated onto a grid finer than its
own.

**Alternative:** interpolate the observation onto the 4 km model grid
(bilinear). This is what the validation did originally.

**Why it was changed:** the two operations answer different questions.
Interpolating a 0.125° analysis onto a 4 km grid evaluates it at points it
never resolved, and every difference then contains the model's
sub-footprint variance — real ocean structure the observation could not
have seen — charged to the model as error. Averaging the model down
compares like with like: the observation reports a spatial mean over its
cell, and after averaging so does the model.

**What it costs:** the skill maps are coarser, so a narrow coastal feature
that the model resolves is no longer visible as a separate cell. RMSE drops
relative to the old convention, and that drop is not the model improving —
it is the removal of an error term that was never the model's fault. **Do
not compare numbers from this version against numbers produced before the
change.**

**Direction per product** (decided from the grids, not hard-coded):

| Product | Grid | Direction |
|---|---|---|
| MUR | 0.01° (~1 km) | **MUR averaged onto the model grid** — it is finer than the model |
| OSTIA | 0.05° | model averaged onto OSTIA |
| REMSS | 0.09° | model averaged onto REMSS |
| MULTIOBS, DUACS L4 | 0.125° | model averaged onto the product |
| SMAP RSS, SMAP JPL | 0.25° | model averaged onto the product |

Each row of `skill_master_table.csv` carries a `grid` column recording which
way it went. Changed in `gogval/regrid.py` (`plan`).

### 12.2 Matching the observation's footprint in time

**Decided:** the model is averaged over **the same time window the product
represents**, centred on the same date, before any pairing. Daily products
are compared against daily model means; the SMAP products, which are daily
maps of an **8-day running mean**, are compared against a centred 8-day
mean of the model.

**Alternative:** compare every product against the model's daily mean.

**Why:** an 8-day running mean has had a week of variability removed from
it. Scoring it against a single model day charges the model for variability
the product cannot contain, in exactly the way the spatial mismatch did.
It depresses correlation and inflates RMSE, and the effect is largest where
the ocean changes fastest — the river plumes, which are the whole point of
looking at salinity here.

**What it costs:** the 8-day model mean is smoother than the model really
is, so the SMAP comparison cannot say anything about sub-weekly error. The
window is also even, so "centred" is ambiguous by half a day; at 8 days
that is immaterial, but it is not exactly the product's own centring.

The window per product is `time_window_days` in `gogval/config.py`; the
table records it.

**Not corrected for:** DUACS L4 is delivered daily, and is treated as
daily, but its optimal interpolation draws on altimeter passes spread over
roughly ten days. Its effective *temporal* resolution is therefore coarser
than one day and the comparison does not account for that.

### 12.3 Coastal cells: how much land is too much

**Decided:** a target cell is kept if **at least half** of it is covered by
valid source data, and set to missing otherwise
(`regrid.NA_THRESHOLD = 0.5`).

**Why:** a 0.125° observation cell on this coastline often straddles the
shore. Requiring it to be entirely ocean throws away the shelf, which is
where the largest errors are. Accepting any sliver of ocean produces cells
averaged from two or three model points, which are noise.

**What it costs:** coastal cells are averaged from a partial sample, so the
shelf scores rest on fewer effective degrees of freedom than the cell count
suggests.

### 12.4 Which model stream feeds which comparison

**Decided:**

| Observation | Model stream | Why |
|---|---|---|
| Daily gridded analyses | `avg_`, daily means | A daily analysis against an instantaneous snapshot would charge the model's own sub-daily variability, including the tide, to model error |
| Profiles | `his_`, daily snapshots | The observation is itself an instantaneous cast |
| Tides | `qck_`, 3-hourly | The only stream fast enough to resolve a semidiurnal signal |

**Not corrected for:** the surface model value is the top s-level, roughly
half a layer below the surface, while the satellite products are
*foundation* SST — the temperature below the diurnal thermocline. These are
close but not identical, and no diurnal correction is applied.

### 12.5 Sea level: anomalies only

**Decided:** model `zeta` and altimeter `sla` are each reduced to anomalies
about their **own mean over the run window** before anything is computed.

**Why:** they are not the same quantity. `sla` is an anomaly about a
1993–2012 mean sea surface referenced to a geoid the model knows nothing
about; `zeta` is height above the model's own resting surface and carries a
volume offset set by the initial condition. Only the variability is
comparable.

**What it costs:** the sea-level **bias is identically zero by
construction** and carries no information — which is why the sea-level
figure shows the variability ratio in its place. Any statement about mean
sea level in this validation would be meaningless.

### 12.6 What is deliberately *not* used as a reference

**Decided:** the model is never scored against the Copernicus global
analysis that supplies its own initial, boundary and nudging fields.

**Why:** that comparison measures how faithfully the downscaling
reproduced its own input. It would return a high correlation and mean
nothing about forecast skill.

**What it costs:** the independent references are sparser and noisier than
the global analysis would be. This is the right trade and it is worth
knowing it was made.

### 12.7 Regional averaging

**Decided:** every score is reported for eight **overlapping** regions as
well as the whole domain, and regional means are **area-weighted** by cell
area.

**Why overlapping:** each region is a question about a process — the
equatorial band crosses the open ocean, the Niger plume sits inside the
shelf. They are not a partition and do not sum to the domain.

**Why area-weighted:** cells are not equal in area, on the curvilinear
model grid or on a regular lat/lon grid where area falls with latitude.
Unweighted means would over-count small cells.

**What it costs:** a cell can appear in several rows, so the rows are not
independent and must not be pooled.

Boundaries are in `gogval/regions.py`, each with its rationale. They are
drawn from the literature on this basin, not fitted to the error field —
choosing region boundaries after seeing where the model fails would
manufacture a result.

### 12.8 Missing data and sample size

**Decided:** pairs are dropped **pairwise** — if either the model or the
observation is missing at a point and time, that pair is dropped from every
statistic, so bias, RMSE and correlation all use exactly the same sample.
Scores from fewer than `metrics.MIN_COUNT` (10) pairs are returned as NaN.

**What it costs:** `n` varies between cells and between regions, so two
scores in the same table may rest on different samples. Every table carries
its own `n`; read it.

### 12.9 Quality control on the in-situ profiles

**Decided:** only IOC quality flags **1 (good) and 2 (probably good)** are
accepted, per value, for temperature, salinity and depth independently.

**Why:** a float with a drifting conductivity cell reports salinities wrong
by several tenths. Without the filter that error is charged to the model.

**What it costs:** flags 3 and 4 are discarded rather than inspected, so a
real event wrongly flagged by the automatic QC is lost with them.

Matchups additionally require the cast to be within **6 km** and **12
hours** of the model column and time. Both are judgement calls: 6 km is
about one model cell, and 12 hours is half a `his_` interval.

### 12.10 Two substitutions forced by availability

**Decided and unavoidable:**

- **EN.4.2.2 → Copernicus in-situ near-real-time.** EN4 is the usual
  reference for T/S profiles and analyses, and is what the validation plan
  named. It is released several months in arrears and has **no 2026
  files**. The Copernicus in-situ products carry the same underlying Argo,
  CTD and XBT measurements, delivered sooner rather than reprocessed, so
  they are less thoroughly bias-corrected than EN4 would be.
- **REMSS MW_IR OI v5.0 → v5.1.** v5.0 is retired and has no granules in
  2026.

### 12.11 Tides

**Decided:** model harmonic constants from the run window are compared
against each gauge's constants fitted to its **full historical record**,
not to the run window.

**Why:** of the six usable gauges only Ascension reports into a late-2026
window, and only for about 72 hours — far short of the 14.8 days needed to
separate M2 from S2. Tidal constants are stationary over decades, so a
cross-epoch comparison is valid and is standard practice.

**What it costs:** it is not a simultaneous comparison. Model constants
come from 2026; gauge constants come from records ending between 2009 and
2026.

**Decided:** K2 and P1 are **inferred** from S2 and K1 using the
equilibrium amplitude ratios, not fitted.

**Why:** they need 183 days to separate. Left free, their energy leaks into
S2 and K1 with a phase set by the analysis window — a systematic error
across the whole grid that looks exactly like a model bias. The control in
section 7 measures the benefit directly: the RMS error of a run-length fit
falls from 0.033 m to 0.011 m for S2 and from 0.019 m to 0.005 m for K1.

**What it costs:** the reported K2 and P1 carry **no information from your
run**. Any constituent whose `difference_over_floor` is near 1 in
`tides/summary_by_constituent.csv` should not be interpreted at all.

**Decided:** latitudes are nudged off the equator by 10⁻³ degrees
(`tides.LAT_EPS`) because `utide`'s nodal corrections contain a 1/sin(φ)
term and fail outright at exactly zero. The displacement is about 100 m,
far below any scale the corrections resolve.

### 12.12 Figures

**Decided:** contours on the skill maps are computed on a **9-cell
boxcar-smoothed copy** of the field; the colour shading is always the raw
field.

**Why:** contouring a noisy field directly produces fragmented lines that
carry no information.

**What it costs:** a contour is a guide to structure, not an exact iso-line
of every cell. Raise `contour_smooth` if lines still fragment, or pass
`contours=False`.

**Decided:** `apply_style()` defaults to presentation sizing (15 pt base,
300 dpi). `apply_style("paper")` restores print sizing (8 pt).

### 12.13 What is not assessed at all

Named here so absence is not mistaken for a passing grade: currents (no
drifter or ADCP comparison), mixed-layer depth, the diurnal cycle, air-sea
flux terms, and any dynamical diagnosis of *why* an error occurs.

---

## 13. Reference: every file in this folder

| File | You run it | What it does |
|---|---|---|
| `job_download_obs.sh` | yes | Submits the observation download |
| `job_tides.sh` | yes | Submits the grid-wide harmonic analysis |
| `job_notebook.sh` | yes | Executes the notebook as a batch job |
| `validate_run.ipynb` | yes | The validation itself — methods, figures, tables |
| `download_obs.py` | sometimes | The download, without Slurm |
| `run_tides.py` | sometimes | The harmonic analysis, without Slurm |
| `gogval/config.py` | edit | Paths, the run being validated, the product registry |
| `gogval/model.py` | no | Opens the `avg_`/`his_`/`qck_` streams; vertical coordinate |
| `gogval/obs.py` | no | Downloads and caches every product |
| `gogval/regions.py` | no | The dynamic-region masks |
| `gogval/regrid.py` | no | Puts observations on the model grid |
| `gogval/metrics.py` | no | Correlation, RMSE, bias and their decompositions |
| `gogval/matchup.py` | no | Along-track and profile matchups |
| `gogval/tides.py` | no | Harmonic analysis and constant comparison |
| `gogval/plots.py` | no | Figures |
| `results/` | — | Output: figures and tables |
| `logs/` | — | Job logs |

### The whole thing, in order

```bash
cd validation

# once
conda activate guinea2
python -m pip install utide gsw cmocean earthaccess nbconvert
python -m pip install --no-cache-dir "h5py==3.14.0"
copernicusmarine login
#   ... and create ~/.netrc, chmod 600

# per run: edit RUN in gogval/config.py, then
sbatch job_download_obs.sh     # ~32 min
sbatch job_tides.sh            # ~9 min
sbatch job_notebook.sh         # ~7 min

# then read
ls results/
```

---

## Data acknowledgements

Any figure or number from this folder carries these:

- **Copernicus Marine Service** — OSTIA SST
  (`SST_GLO_SST_L4_NRT_OBSERVATIONS_010_001`), MULTIOBS surface salinity
  (`MULTIOBS_GLO_PHY_S_SURFACE_MYNRT_015_013`), DUACS sea level
  (`SEALEVEL_GLO_PHY_L4_NRT_008_046` and `SEALEVEL_GLO_PHY_L3_NRT_008_044`),
  in-situ TAC (`INSITU_GLO_PHY_TS_OA_NRT_013_002`,
  `INSITU_GLO_PHYBGCWAV_DISCRETE_MYNRT_013_030`).
- **NASA PO.DAAC** — JPL MUR L4 v4.1; Remote Sensing Systems MW_IR OI v5.1;
  RSS SMAP L3 SSS V6; JPL SMAP CAP L3 SSS V5.
- **University of Hawaii Sea Level Center** — fast-delivery tide-gauge records.
- **TPXO** — tidal harmonics used to force the model.

### Two substitutions, and why

- **EN.4.2.2** is the usual reference for T/S profiles and analyses, and is
  what you will see cited elsewhere. It is released several months in arrears
  and has no 2026 files, so the Copernicus in-situ near-real-time products
  stand in — the same underlying Argo, CTD and XBT measurements, delivered
  sooner rather than reprocessed.
- **REMSS MW_IR OI v5.0** is retired and has no granules in 2026. **v5.1** is
  used instead.

### A note on the tide gauges

Almost every Gulf of Guinea tide gauge stopped reporting years ago. Of the
six usable stations, only Ascension reaches into a late-2026 run window, and
only for about 72 hours — far short of the 14.8 days needed to separate M2
from S2. **No gauge can be analysed over the run window itself.**

Tidal constants are stationary over decades, so the comparison is made
between the model's constants and each gauge's constants from its *full
historical record*. That is standard practice for assessing tidal models, and
it makes the stations that stopped in 2009 as useful as the one still
running. It does mean the comparison is across epochs, which is listed among
the caveats in the notebook.
