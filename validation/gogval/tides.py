r"""
Tidal harmonic analysis of the model and of the gauges.

The approach follows the validation note: fit harmonic constants at every
model grid point, fit the same constants to the observations, and compare.
``utide`` is used throughout - it is the maintained Python implementation of
the T_TIDE method, and it applies the nodal/satellite corrections that make
constants from records of different length and epoch comparable.

What a 38-day record can and cannot do
--------------------------------------
Two constituents can only be separated if the record is longer than their
synodic period (the Rayleigh criterion).  For this run, 38 days:

==========  ===================  ==============
pair        synodic period (d)   38-day record
==========  ===================  ==============
M2 / S2     14.77                resolved
K1 / O1     13.66                resolved
M2 / N2     27.55                resolved
S2 / K2     182.6                NOT resolved
K1 / P1     182.6                NOT resolved
==========  ===================  ==============

K2 and P1 are therefore *inferred* from S2 and K1 by utide using the standard
equilibrium ratios, not independently determined, and their values carry no
information from this run.  :func:`rayleigh_report` prints this table from
the record actually used, so it can never go stale.

Separately, the ``qck_`` stream is 3-hourly, so its Nyquist period is 6 hours.
M4 (6.21 h) and MS4 (6.10 h) sit just outside it and are reported as
indicative only; anything faster is aliased and is not requested.

Two numerical traps, both handled here
--------------------------------------
1. ``utide.solve`` raises ``LinAlgError`` at exactly latitude 0, because the
   latitude-dependent satellite corrections contain a :math:`1/\sin(\phi)`
   term.  This domain straddles the equator, so latitudes are nudged off zero
   by :data:`LAT_EPS` - a displacement of about 100 m, far below any scale
   the nodal corrections resolve.
2. Fitting 277 000 grid points one at a time takes about 90 core-minutes, so
   :func:`fit_grid` spreads the columns over a process pool.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import xarray as xr

from . import config

#: Latitude offset applied to avoid the singularity at the equator, degrees.
LAT_EPS = 1e-3


# --------------------------------------------------------------------------
# One series
# --------------------------------------------------------------------------


def _safe_lat(lat: float) -> float:
    """Move a latitude off the equator, where utide's corrections blow up."""
    if abs(lat) < LAT_EPS:
        return LAT_EPS if lat >= 0 else -LAT_EPS
    return float(lat)


def inference(spec: dict | None = None):
    """Build utide's inference argument from :data:`gogval.config.INFERRED`.

    Returns ``None`` when inference is disabled, so the same code path serves
    both the inferred and the uninferred fit used in the section 8.2 control.
    """
    from utide.utilities import Bunch

    spec = config.INFERRED if spec is None else spec
    if not spec:
        return None
    names = list(spec)
    return Bunch(
        inferred_names=names,
        reference_names=[spec[n]["reference"] for n in names],
        amp_ratios=[spec[n]["amp_ratio"] for n in names],
        phase_offsets=[spec[n]["phase_offset"] for n in names],
    )


def fit_series(
    time,
    y,
    lat: float,
    constituents: tuple[str, ...] | None = None,
    conf_int: str = "none",
    trend: bool = False,
    infer: object | str = "default",
) -> dict:
    """Harmonic constants for one time series.

    Parameters
    ----------
    time
        Timestamps; anything ``pandas.to_datetime`` accepts.
    y
        Sea level, in metres.  Gaps may be NaN; utide handles them.
    conf_int
        ``"none"`` (fast, used for the grid) or ``"MC"``/``"linear"`` for
        confidence intervals, used at the gauges where they are reported.
    trend
        Left False: a 38-day record cannot separate a linear trend from the
        long-period constituents, and fitting one absorbs part of Mf/Mm.

    Returns
    -------
    dict
        ``name`` -> array of constituent names, ``A`` amplitudes (m),
        ``g`` Greenwich phase lags (degrees), ``A_ci``/``g_ci`` when
        requested, and ``n`` the number of valid samples used.
    """
    import utide

    t = pd.to_datetime(np.asarray(time))
    yy = np.asarray(y, dtype="float64")
    good = np.isfinite(yy)
    if good.sum() < 4:
        return {"name": np.array([]), "A": np.array([]), "g": np.array([]), "n": int(good.sum())}

    kw = dict(lat=_safe_lat(lat), method="ols", conf_int=conf_int,
              verbose=False, trend=trend)
    if constituents is not None:
        kw["constit"] = list(constituents)
    # ``infer="default"`` applies config.INFERRED; ``None`` disables it.
    inf = inference() if infer == "default" else infer
    if inf is not None:
        kw["infer"] = inf

    sol = utide.solve(t.values, yy, **kw)
    out = {
        "name": np.asarray(sol.name),
        "A": np.asarray(sol.A, dtype="float64"),
        "g": np.asarray(sol.g, dtype="float64"),
        "n": int(good.sum()),
    }
    for extra in ("A_ci", "g_ci"):
        if hasattr(sol, extra):
            out[extra] = np.asarray(getattr(sol, extra), dtype="float64")
    return out


def to_frame(fit: dict, constituents: tuple[str, ...] | None = None, **extra) -> pd.DataFrame:
    """Turn one :func:`fit_series` result into a tidy frame of constants."""
    df = pd.DataFrame({"constituent": fit["name"], "amplitude_m": fit["A"], "phase_deg": fit["g"]})
    for c in ("A_ci", "g_ci"):
        if c in fit:
            df[c.replace("A_ci", "amplitude_ci_m").replace("g_ci", "phase_ci_deg")] = fit[c]
    if constituents is not None:
        df = df[df["constituent"].isin(constituents)]
    df["n_samples"] = fit.get("n", np.nan)
    for k, v in extra.items():
        df[k] = v
    return df.reset_index(drop=True)


# --------------------------------------------------------------------------
# Every grid point
# --------------------------------------------------------------------------

_GRID_STATE: dict = {}


def _init_worker(times, y2d, lats, constituents, infer):
    _GRID_STATE.update(times=times, y2d=y2d, lats=lats,
                       constituents=constituents, infer=infer)


def _fit_column(k: int):
    """Fit one water column's surface series; returns (amplitudes, phases)."""
    import utide

    st = _GRID_STATE
    y = st["y2d"][:, k]
    if not np.isfinite(y).any():
        n = len(st["constituents"])
        return np.full(n, np.nan), np.full(n, np.nan)
    kw = dict(lat=_safe_lat(st["lats"][k]), constit=list(st["constituents"]),
              method="ols", conf_int="none", verbose=False, trend=False)
    if st.get("infer") is not None:
        kw["infer"] = st["infer"]
    try:
        sol = utide.solve(st["times"], y, **kw)
    except Exception:
        n = len(st["constituents"])
        return np.full(n, np.nan), np.full(n, np.nan)
    # utide returns constituents sorted by amplitude; reorder to the
    # requested order so every column lines up.
    idx = {nm: i for i, nm in enumerate(sol.name)}
    A = np.array([sol.A[idx[c]] if c in idx else np.nan for c in st["constituents"]])
    g = np.array([sol.g[idx[c]] if c in idx else np.nan for c in st["constituents"]])
    return A, g


def fit_grid(
    zeta: xr.DataArray,
    grid: xr.Dataset,
    constituents: tuple[str, ...] = config.CONSTITUENTS,
    n_workers: int | None = None,
    subsample: int = 1,
    infer: object | str = "default",
    verbose: bool = True,
) -> xr.Dataset:
    """Harmonic constants at every (wet) model grid point.

    Parameters
    ----------
    zeta
        3-hourly free surface, dims ``(time, eta_rho, xi_rho)``.
    subsample
        Take every ``subsample``-th point in each direction.  ``1`` fits the
        whole grid (about 2 minutes on 48 cores); larger values are for
        quick looks.

    Returns
    -------
    xr.Dataset
        ``amplitude`` and ``phase`` with dims ``(constituent, eta_rho, xi_rho)``,
        plus the coordinates needed to map them.
    """
    import multiprocessing as mp

    n_workers = n_workers or max(len(os_sched_affinity()) - 1, 1)

    z = zeta.isel(eta_rho=slice(None, None, subsample), xi_rho=slice(None, None, subsample))
    g = grid.isel(eta_rho=slice(None, None, subsample), xi_rho=slice(None, None, subsample))

    z = z.transpose("time", "eta_rho", "xi_rho").load()
    nt, ny, nx = z.shape
    y2d = z.values.reshape(nt, ny * nx)
    lats = g["lat_rho"].values.ravel()
    times = pd.to_datetime(z["time"].values).values

    wet = np.isfinite(y2d).any(axis=0)
    cols = np.nonzero(wet)[0]
    if verbose:
        print(f"  harmonic fit: {cols.size} wet columns of {ny*nx}, "
              f"{nt} samples each, {n_workers} workers")

    nc = len(constituents)
    A = np.full((nc, ny * nx), np.nan)
    G = np.full((nc, ny * nx), np.nan)

    inf = inference() if infer == "default" else infer
    if verbose and inf is not None:
        print(f"  inferring {list(inf['inferred_names'])} from "
              f"{list(inf['reference_names'])}")

    ctx = mp.get_context("fork")
    with ctx.Pool(n_workers, initializer=_init_worker,
                  initargs=(times, y2d, lats, tuple(constituents), inf)) as pool:
        for k, (a, p) in zip(cols, pool.imap(_fit_column, cols, chunksize=64)):
            A[:, k] = a
            G[:, k] = p

    dims = ("constituent", "eta_rho", "xi_rho")
    out = xr.Dataset(
        {
            "amplitude": (dims, A.reshape(nc, ny, nx)),
            "phase": (dims, G.reshape(nc, ny, nx)),
        },
        coords={
            "constituent": list(constituents),
            "lon_rho": g["lon_rho"],
            "lat_rho": g["lat_rho"],
        },
    )
    out["amplitude"].attrs.update(units="m", long_name="tidal amplitude")
    out["phase"].attrs.update(units="degrees", long_name="Greenwich phase lag")
    out.attrs.update(
        record_days=float((z["time"][-1] - z["time"][0]) / np.timedelta64(1, "D")),
        sampling_hours=float((z["time"][1] - z["time"][0]) / np.timedelta64(1, "h")),
        method="utide.solve, OLS, nodal corrections on, no trend",
        subsample=subsample,
    )
    return out


def os_sched_affinity():
    """CPUs this process may use - the count Slurm actually granted."""
    import os

    try:
        return os.sched_getaffinity(0)
    except AttributeError:  # pragma: no cover
        return set(range(os.cpu_count() or 1))


# --------------------------------------------------------------------------
# Comparing constants
# --------------------------------------------------------------------------


def complex_difference(A_model, g_model, A_obs, g_obs) -> np.ndarray:
    r"""Complex vector difference between two sets of harmonic constants.

    .. math::
        D = \sqrt{\tfrac{1}{2}\left[
            (A_m\cos g_m - A_o\cos g_o)^2 +
            (A_m\sin g_m - A_o\sin g_o)^2 \right]}

    This is the standard single number for tidal model error.  It combines
    amplitude and phase error, and unlike comparing amplitudes alone it
    penalises a tide of the right size arriving at the wrong time.  The
    factor of one half makes it the RMS of the difference signal over a
    tidal cycle.
    """
    A_model = np.asarray(A_model, dtype="float64")
    A_obs = np.asarray(A_obs, dtype="float64")
    gm = np.radians(np.asarray(g_model, dtype="float64"))
    go = np.radians(np.asarray(g_obs, dtype="float64"))
    return np.sqrt(0.5 * ((A_model * np.cos(gm) - A_obs * np.cos(go)) ** 2
                          + (A_model * np.sin(gm) - A_obs * np.sin(go)) ** 2))


def phase_difference(g_model, g_obs) -> np.ndarray:
    """Signed phase difference wrapped to (-180, 180] degrees."""
    d = np.asarray(g_model, dtype="float64") - np.asarray(g_obs, dtype="float64")
    return (d + 180.0) % 360.0 - 180.0


def rayleigh_report(record_days: float) -> pd.DataFrame:
    """Which constituent pairs the record can separate, computed from its length."""
    rows = []
    for (a, b), period in config.RAYLEIGH_PAIRS.items():
        rows.append(
            {
                "pair": f"{a}/{b}",
                "synodic_period_days": period,
                "record_days": round(record_days, 2),
                "resolved": bool(record_days >= period),
            }
        )
    return pd.DataFrame(rows).sort_values("synodic_period_days").reset_index(drop=True)


# --------------------------------------------------------------------------
# Spatial high-pass, per the validation note
# --------------------------------------------------------------------------


def spatial_highpass(field: xr.DataArray, window: int = 15) -> xr.DataArray:
    """Remove the large-scale part of a map, keeping the short-scale structure.

    The validation note asks for a spatial high-pass before comparing model
    and altimeter sea level, so that the comparison is not dominated by the
    large-scale signal both fields share (and which the altimeter's mean
    dynamic topography largely sets).  What is left is the short-wavelength
    structure that actually tests the model's dynamics.

    Implemented as the field minus a boxcar running mean of ``window`` cells
    - about 60 km at the 4 km model spacing.
    """
    dims = {d: window for d in ("eta_rho", "xi_rho") if d in field.dims}
    if not dims:
        dims = {d: window for d in field.dims if d not in ("time", "constituent")}
    low = field.rolling(**dims, center=True, min_periods=max(window * window // 4, 1)).mean()
    out = field - low
    out.attrs.update(field.attrs)
    out.attrs["filter"] = f"high-pass: minus {window}-cell boxcar mean"
    return out
