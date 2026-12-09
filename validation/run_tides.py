#!/usr/bin/env python
"""
Harmonic analysis of the modelled sea level at every grid point.

Fitting 230 000 water columns one at a time takes roughly 90 core-minutes,
which is too slow to sit inside an interactive notebook.  This script does
it once on a compute node and caches the result; the notebook loads the
cache and shows the same code path for reproducing it.

    python run_tides.py                 # whole grid, all available cores
    python run_tides.py --subsample 4   # quick look, every 4th point

Output: ``<OBS_ROOT>/tides/model_constants_<tag>.nc`` with amplitude and
phase per constituent, plus the gauge constants in
``gauge_constants_<tag>.csv``.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gogval import config, model, obs, tides  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--subsample", type=int, default=1)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--skip-gauges", action="store_true")
    args = ap.parse_args(argv)

    config.ensure_dirs()
    out_dir = config.OBS_ROOT / "tides"
    out_dir.mkdir(parents=True, exist_ok=True)

    # ---------------- model ----------------
    print("loading 3-hourly zeta ...", flush=True)
    z = model.zeta_3hourly()
    g = model.grid()
    record_days = float((z["time"][-1] - z["time"][0]) / np.timedelta64(1, "D"))
    print(f"  {z.sizes['time']} samples over {record_days:.2f} days", flush=True)
    print(tides.rayleigh_report(record_days).to_string(index=False), flush=True)

    t0 = time.time()
    const = tides.fit_grid(z, g, constituents=config.CONSTITUENTS,
                           n_workers=args.workers, subsample=args.subsample)
    print(f"grid fit done in {time.time()-t0:.0f}s", flush=True)

    f_out = out_dir / f"model_constants_{config.RUN.tag}.nc"
    const.to_netcdf(f_out)
    print(f"wrote {f_out}", flush=True)
    for c in const["constituent"].values:
        a = const["amplitude"].sel(constituent=c)
        print(f"  {c:4s} amplitude: median {float(a.median()):.4f} m, "
              f"max {float(a.max()):.4f} m", flush=True)

    # ---------------- gauges ----------------
    if args.skip_gauges:
        return 0

    rows = []
    for gauge in config.GAUGES:
        try:
            obs.fetch_gauge(gauge)
            s = obs.load_gauge(gauge)
        except Exception as exc:
            print(f"  {gauge.name}: unavailable ({type(exc).__name__})", flush=True)
            continue
        if s.empty:
            continue

        # Full record: the best-determined constants the gauge can give.
        fit_full = tides.fit_series(s.index, s.values, gauge.lat,
                                    constituents=config.CONSTITUENTS, conf_int="linear")
        df = tides.to_frame(fit_full, config.CONSTITUENTS, station=gauge.name,
                            uhslc_id=gauge.uhslc_id, lon=gauge.lon, lat=gauge.lat,
                            basis="full record",
                            record_start=str(s.index[0].date()),
                            record_end=str(s.index[-1].date()),
                            record_days=round((s.index[-1] - s.index[0]).days, 1))
        rows.append(df)

        # A window the same length as the run, taken from the end of the
        # record.  Comparing this with the full-record fit shows how much of
        # the model-gauge difference is simply record length.
        end = s.index[-1]
        win = s[s.index >= end - pd.Timedelta(days=record_days)]
        if len(win) > 24 * 14:
            fit_win = tides.fit_series(win.index, win.values, gauge.lat,
                                       constituents=config.CONSTITUENTS, conf_int="linear")
            rows.append(
                tides.to_frame(fit_win, config.CONSTITUENTS, station=gauge.name,
                               uhslc_id=gauge.uhslc_id, lon=gauge.lon, lat=gauge.lat,
                               basis=f"last {record_days:.0f} days",
                               record_start=str(win.index[0].date()),
                               record_end=str(win.index[-1].date()),
                               record_days=round(record_days, 1))
            )
        print(f"  {gauge.name}: {len(s)} hourly values, "
              f"{s.index[0].date()} to {s.index[-1].date()}", flush=True)

    if rows:
        gdf = pd.concat(rows, ignore_index=True)
        f_g = out_dir / f"gauge_constants_{config.RUN.tag}.csv"
        gdf.to_csv(f_g, index=False)
        print(f"wrote {f_g}  ({gdf['station'].nunique()} stations)", flush=True)

    # ---------------- record-length control ----------------
    ctrl = record_length_control(record_days)
    if not ctrl.empty:
        f_c = out_dir / f"record_length_control_{config.RUN.tag}.csv"
        ctrl.to_csv(f_c, index=False)
        print(f"\nwrote {f_c}", flush=True)
        print(summarise_control(ctrl).to_string(index=False), flush=True)
    return 0


def record_length_control(record_days: float) -> pd.DataFrame:
    """How much of a constant's error is record length rather than the model.

    For each gauge, the constants are fitted twice: once to the full
    multi-decade record, which is as close to truth as this comparison can
    get, and once to a window the same length as the model run.  The
    difference between the two is what a 38-day analysis costs, with no model
    involved at all.

    Both window fits are done with and without inference of K2 and P1, which
    is what justifies inferring them in the model fit.
    """
    rows = []
    for gauge in config.GAUGES:
        try:
            s = obs.load_gauge(gauge)
        except Exception:
            continue
        if s.empty:
            continue
        win = s[s.index >= s.index[-1] - pd.Timedelta(days=record_days)]
        if len(win) < 24 * 30:
            continue

        truth = tides.fit_series(s.index, s.values, gauge.lat,
                                 constituents=config.CONSTITUENTS)
        t_idx = {n: i for i, n in enumerate(truth["name"])}

        for label, inf in (("no inference", None), ("K2,P1 inferred", "default")):
            fit = tides.fit_series(win.index, win.values, gauge.lat,
                                   constituents=config.CONSTITUENTS, infer=inf)
            f_idx = {n: i for i, n in enumerate(fit["name"])}
            for cn in config.CONSTITUENTS:
                if cn not in t_idx or cn not in f_idx:
                    continue
                A_t, g_t = truth["A"][t_idx[cn]], truth["g"][t_idx[cn]]
                A_w, g_w = fit["A"][f_idx[cn]], fit["g"][f_idx[cn]]
                rows.append(
                    {
                        "station": gauge.name,
                        "constituent": cn,
                        "treatment": label,
                        "amplitude_full": A_t,
                        "amplitude_window": A_w,
                        "phase_full": g_t,
                        "phase_window": g_w,
                        "d_amplitude": A_w - A_t,
                        "d_phase": float(tides.phase_difference(g_w, g_t)),
                        "complex_difference": float(
                            tides.complex_difference(A_w, g_w, A_t, g_t)
                        ),
                    }
                )
    return pd.DataFrame(rows)


def summarise_control(ctrl: pd.DataFrame) -> pd.DataFrame:
    """RMS complex error of a run-length fit, per constituent and treatment."""
    out = (
        ctrl.groupby(["constituent", "treatment"])["complex_difference"]
        .agg(rms=lambda v: float(np.sqrt(np.mean(np.square(v)))), n="size")
        .reset_index()
        .pivot(index="constituent", columns="treatment", values="rms")
        .reset_index()
    )
    return out


if __name__ == "__main__":
    raise SystemExit(main())
