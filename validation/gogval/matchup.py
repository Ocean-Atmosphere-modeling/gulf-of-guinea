"""
Matching the model to un-gridded observations.

Two kinds of observation cannot be regridded, because they are not grids:
altimeter passes along a track, and profiles at scattered casts.  Both are
handled by sampling the model where and when the observation was taken.

Sea level needs one extra step that the gridded comparisons also need, and
it is the most common way a sea-level comparison goes wrong:

    **The model's ``zeta`` and the altimeter's ``sla`` are not the same
    quantity.**  ``sla`` is an anomaly about a 1993-2012 mean sea surface,
    referenced to a geoid the model knows nothing about; ``zeta`` is height
    above the model's own undisturbed surface and includes a volume offset
    set by the initial condition.  Only their *variability* is comparable.

Both are therefore converted to anomalies about their own mean over the run
window before anything is computed.  That removes the unknowable constant and
leaves exactly what the comparison can test.  The same reasoning applies in
space: a spatial mean is removed per time step when the question is about
spatial structure rather than basin-mean volume.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import xarray as xr

from . import config, regrid


# --------------------------------------------------------------------------
# Along-track sea level
# --------------------------------------------------------------------------


def track_matchup(
    tracks: pd.DataFrame,
    zeta: xr.DataArray,
    grid: xr.Dataset,
    max_separation_km: float = 6.0,
    demean: str = "window",
    verbose: bool = True,
) -> pd.DataFrame:
    """Sample the model sea level at every along-track observation.

    Parameters
    ----------
    tracks
        Frame from :func:`gogval.obs.open_tracks` with ``time, lon, lat, sla``.
    zeta
        Model sea level with a ``time`` dimension; daily means are the right
        input because DUACS products are detided and daily.
    max_separation_km
        Observations whose nearest wet model cell is further away than this
        are dropped.  At 4 km grid spacing, 6 km keeps points whose nearest
        cell is adjacent and removes points over land or outside the domain.
    demean
        ``"window"`` removes each field's mean over the whole run (the
        default, and the only choice that leaves the along-track structure
        intact); ``"pass"`` removes a mean per satellite pass, which also
        removes any large-scale offset that varies between passes.

    Returns
    -------
    pd.DataFrame
        ``time, lon, lat, mission, sla_obs, zeta_model`` plus the
        de-meaned ``obs_anom`` and ``model_anom`` that the metrics use.
    """
    if tracks.empty:
        return tracks.assign(zeta_model=np.nan, obs_anom=np.nan, model_anom=np.nan)

    jj, ii, sep = regrid.nearest_grid_index(grid, tracks["lon"].values, tracks["lat"].values)
    keep = np.isfinite(sep) & (sep <= max_separation_km)

    df = tracks.loc[keep].copy()
    df["eta_rho"] = jj[keep]
    df["xi_rho"] = ii[keep]
    df["separation_km"] = sep[keep]

    z = zeta.load()
    times = pd.to_datetime(z["time"].values)

    # Nearest model time.  Daily means are centred at midday, so the largest
    # possible offset is 12 hours, which is recorded for inspection.
    ti = np.abs(times.values[None, :] - df["time"].values[:, None]).argmin(axis=1)
    df["model_time"] = times[ti]
    df["dt_hours"] = (df["model_time"] - df["time"]).dt.total_seconds() / 3600.0

    zv = z.transpose("time", "eta_rho", "xi_rho").values
    df["zeta_model"] = zv[ti, df["eta_rho"].values, df["xi_rho"].values]
    df = df.dropna(subset=["zeta_model", "sla"])

    if demean == "pass":
        grp = df.groupby(["mission", df["time"].dt.floor("6h")])
        df["obs_anom"] = df["sla"] - grp["sla"].transform("mean")
        df["model_anom"] = df["zeta_model"] - grp["zeta_model"].transform("mean")
    else:
        df["obs_anom"] = df["sla"] - df["sla"].mean()
        df["model_anom"] = df["zeta_model"] - df["zeta_model"].mean()

    df = df.rename(columns={"sla": "sla_obs"})
    if verbose:
        print(f"  along-track: {len(tracks)} points -> {len(df)} matchups "
              f"(|dt| <= {df['dt_hours'].abs().max():.1f} h, "
              f"separation <= {df['separation_km'].max():.1f} km)")
    return df.reset_index(drop=True)


# --------------------------------------------------------------------------
# Profiles
# --------------------------------------------------------------------------

#: Standard depths the comparison is interpolated onto, in metres.  Spacing
#: follows the vertical structure: fine through the mixed layer and the
#: thermocline, coarse below, where gradients are weak.
STANDARD_DEPTHS = np.array(
    [0, 5, 10, 15, 20, 25, 30, 40, 50, 60, 75, 100, 125, 150, 200, 250, 300,
     400, 500, 600, 700, 800, 1000, 1200, 1500, 2000],
    dtype="float64",
)


def profile_matchup(
    profiles: pd.DataFrame,
    his: xr.Dataset,
    grid: xr.Dataset,
    max_separation_km: float = 6.0,
    max_dt_hours: float = 12.0,
    depths: np.ndarray = STANDARD_DEPTHS,
    verbose: bool = True,
) -> pd.DataFrame:
    """Model and observed temperature and salinity on common depths.

    For each cast the nearest wet model column and nearest model time are
    taken, the model's terrain-following levels are converted to depth, and
    both profiles are interpolated onto ``depths``.  Interpolation is linear
    in depth and is not extrapolated: levels above the shallowest or below
    the deepest valid sample become NaN on both sides, so every retained
    comparison uses data that both the model and the float actually provide.

    Returns one row per cast and depth, with ``temp_model``, ``temp_obs``,
    ``salt_model``, ``salt_obs`` and the matchup diagnostics.
    """
    from .model import z_rho

    if profiles.empty:
        return pd.DataFrame()

    casts = (
        profiles.groupby(["file", "time"], as_index=False)
        .agg(lon=("lon", "first"), lat=("lat", "first"), platform=("platform", "first"))
    )
    jj, ii, sep = regrid.nearest_grid_index(grid, casts["lon"].values, casts["lat"].values)
    casts["eta_rho"], casts["xi_rho"], casts["separation_km"] = jj, ii, sep
    casts = casts[np.isfinite(sep) & (sep <= max_separation_km)].reset_index(drop=True)

    mtimes = pd.to_datetime(his["ocean_time"].values)
    ti = np.abs(mtimes.values[None, :] - casts["time"].values[:, None]).argmin(axis=1)
    casts["model_time"] = mtimes[ti]
    casts["dt_hours"] = (casts["model_time"] - casts["time"]).dt.total_seconds() / 3600.0
    casts = casts[casts["dt_hours"].abs() <= max_dt_hours].reset_index(drop=True)

    if verbose:
        print(f"  profiles: {len(casts)} casts matched "
              f"(of {profiles.groupby(['file','time']).ngroups} in domain and window)")

    rows = []
    for _, c in casts.iterrows():
        col = his.isel(eta_rho=int(c["eta_rho"]), xi_rho=int(c["xi_rho"]))
        col = col.sel(ocean_time=c["model_time"])
        gg = grid.isel(eta_rho=int(c["eta_rho"]), xi_rho=int(c["xi_rho"]))
        zm = -np.asarray(z_rho(col, gg, zeta=col["zeta"] if "zeta" in col else None).values)
        tm = np.asarray(col["temp"].values, dtype="float64")
        sm = np.asarray(col["salt"].values, dtype="float64")
        order = np.argsort(zm)
        zm, tm, sm = zm[order], tm[order], sm[order]

        obs = profiles[(profiles["file"] == c["file"]) & (profiles["time"] == c["time"])]
        zo = obs["depth"].to_numpy(dtype="float64")
        to = obs["temp"].to_numpy(dtype="float64")
        so = obs["salt"].to_numpy(dtype="float64")
        o_order = np.argsort(zo)
        zo, to, so = zo[o_order], to[o_order], so[o_order]

        rows.append(
            pd.DataFrame(
                {
                    "file": c["file"],
                    "platform": c["platform"],
                    "time": c["time"],
                    "lon": c["lon"],
                    "lat": c["lat"],
                    "separation_km": c["separation_km"],
                    "dt_hours": c["dt_hours"],
                    "depth": depths,
                    "temp_model": _interp_nan(depths, zm, tm),
                    "salt_model": _interp_nan(depths, zm, sm),
                    "temp_obs": _interp_nan(depths, zo, to),
                    "salt_obs": _interp_nan(depths, zo, so),
                }
            )
        )
    if not rows:
        return pd.DataFrame()
    out = pd.concat(rows, ignore_index=True)
    return out


def _interp_nan(xi: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Linear interpolation that returns NaN outside the data, never extrapolates."""
    good = np.isfinite(x) & np.isfinite(y)
    if good.sum() < 2:
        return np.full_like(xi, np.nan, dtype="float64")
    xg, yg = x[good], y[good]
    out = np.interp(xi, xg, yg, left=np.nan, right=np.nan)
    return out


def profile_skill_by_depth(matched: pd.DataFrame, variable: str = "temp",
                           min_count: int = 5) -> pd.DataFrame:
    """Bias, RMSE and correlation at each standard depth."""
    m = f"{variable}_model"
    o = f"{variable}_obs"
    rows = []
    for depth, sub in matched.groupby("depth"):
        d = sub[[m, o]].dropna()
        n = len(d)
        if n < min_count:
            rows.append({"depth": depth, "n": n, "bias": np.nan,
                         "rmse": np.nan, "r": np.nan})
            continue
        diff = d[m] - d[o]
        rows.append(
            {
                "depth": depth,
                "n": n,
                "bias": float(diff.mean()),
                "rmse": float(np.sqrt((diff**2).mean())),
                "r": float(d[m].corr(d[o])) if d[m].std() and d[o].std() else np.nan,
            }
        )
    return pd.DataFrame(rows).sort_values("depth").reset_index(drop=True)
