r"""
Model skill metrics.

Three numbers, following the definitions on the validation slide.  Writing
:math:`m` for the model and :math:`o` for the observation, both sampled at
the same places and times:

**Correlation**

.. math::
    r = \frac{\operatorname{cov}(m, o)}{\sigma_m \, \sigma_o}

Does the model vary together with the observations?  It is insensitive to a
constant offset and to a constant scaling, so a model can correlate perfectly
while being uniformly 2 degrees too warm.

**Root-mean-square error**

.. math::
    \mathrm{RMSE} = \sqrt{\left\langle (m - o)^2 \right\rangle}

The typical size of the model-observation difference, in the units of the
variable.  It is the only one of the three that is sensitive to every kind of
error at once, and it is dominated by the largest differences.

**Bias**

.. math::
    \mathrm{bias} = \left\langle m - o \right\rangle

The mean offset.  Positive means the model is high (too warm, too salty, too
high a sea level).

Two decompositions are also provided, because they separate error types that
the three numbers above conflate:

* **Centred RMSE**, :math:`\mathrm{RMSE}_c^2 = \mathrm{RMSE}^2 - \mathrm{bias}^2`.
  The part of the error that is not a constant offset.
* **Standard-deviation ratio**, :math:`\sigma_m / \sigma_o`.  Below 1 the
  model is too smooth, above 1 too variable.  With :math:`r` it determines the
  position of a point on a Taylor diagram.

Conventions used throughout
---------------------------
* Pairs where either value is missing are dropped, pairwise, before anything
  is computed.  Every function also returns ``n``, the number of pairs it
  actually used, and returns NaN where ``n < min_count``.
* Nothing is area-weighted by default.  Area weighting is applied explicitly
  in :func:`regional_table`, where cell areas are known.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd
import xarray as xr


#: Minimum number of valid pairs below which a score is reported as NaN
#: rather than as a number that means nothing.
MIN_COUNT = 10


# --------------------------------------------------------------------------
# Core, on plain arrays
# --------------------------------------------------------------------------


@dataclass
class Skill:
    """The full set of scores for one model-observation pairing."""

    n: int
    bias: float
    rmse: float
    crmse: float
    r: float
    sd_model: float
    sd_obs: float
    sd_ratio: float
    mean_model: float
    mean_obs: float

    def as_dict(self) -> dict:
        return asdict(self)


def skill(model, obs, min_count: int = MIN_COUNT) -> Skill:
    """All scores for one pair of flat arrays, dropping missing pairs."""
    m = np.asarray(model, dtype="float64").ravel()
    o = np.asarray(obs, dtype="float64").ravel()
    if m.shape != o.shape:
        raise ValueError(f"shape mismatch: model {m.shape} vs obs {o.shape}")

    good = np.isfinite(m) & np.isfinite(o)
    n = int(good.sum())
    if n < min_count:
        nan = float("nan")
        return Skill(n, nan, nan, nan, nan, nan, nan, nan, nan, nan)

    m, o = m[good], o[good]
    d = m - o
    bias = float(d.mean())
    rmse = float(np.sqrt((d**2).mean()))
    # Centred RMSE: the error left once the mean offset is removed.
    crmse = float(np.sqrt(max(rmse**2 - bias**2, 0.0)))
    sd_m = float(m.std(ddof=1))
    sd_o = float(o.std(ddof=1))
    # Correlation is undefined if either field is constant.
    if sd_m == 0 or sd_o == 0:
        r = float("nan")
    else:
        r = float(np.corrcoef(m, o)[0, 1])
    return Skill(
        n=n,
        bias=bias,
        rmse=rmse,
        crmse=crmse,
        r=r,
        sd_model=sd_m,
        sd_obs=sd_o,
        sd_ratio=float(sd_m / sd_o) if sd_o else float("nan"),
        mean_model=float(m.mean()),
        mean_obs=float(o.mean()),
    )


# --------------------------------------------------------------------------
# Along one dimension, keeping the others: maps and time series
# --------------------------------------------------------------------------


def _pairwise_valid(model: xr.DataArray, obs: xr.DataArray) -> tuple[xr.DataArray, xr.DataArray]:
    """Mask both arrays wherever either is missing, so every statistic uses
    exactly the same sample."""
    good = model.notnull() & obs.notnull()
    return model.where(good), obs.where(good)


def skill_map(model: xr.DataArray, obs: xr.DataArray, dim: str = "time",
              min_count: int = MIN_COUNT) -> xr.Dataset:
    """Collapse ``dim`` to get one score per remaining grid cell.

    With ``dim="time"`` this gives the maps of bias, RMSE and correlation that
    show *where* the model is wrong.
    """
    m, o = _pairwise_valid(model, obs)
    n = m.notnull().sum(dim)
    d = m - o

    bias = d.mean(dim)
    mse = (d**2).mean(dim)
    rmse = np.sqrt(mse)
    crmse = np.sqrt(np.maximum(mse - bias**2, 0.0))

    mm, om = m.mean(dim), o.mean(dim)
    sd_m = m.std(dim, ddof=1)
    sd_o = o.std(dim, ddof=1)
    cov = ((m - mm) * (o - om)).sum(dim) / (n - 1)
    r = cov / (sd_m * sd_o)

    out = xr.Dataset(
        {
            "n": n,
            "bias": bias,
            "rmse": rmse,
            "crmse": crmse,
            "r": r,
            "sd_model": sd_m,
            "sd_obs": sd_o,
            "sd_ratio": sd_m / sd_o,
        }
    )
    enough = n >= min_count
    for v in out.data_vars:
        if v != "n":
            out[v] = out[v].where(enough)

    out["bias"].attrs.update(long_name="mean model minus observation")
    out["rmse"].attrs.update(long_name="root-mean-square difference")
    out["crmse"].attrs.update(long_name="centred root-mean-square difference")
    out["r"].attrs.update(long_name="Pearson correlation in time")
    out["n"].attrs.update(long_name="number of valid pairs")
    out.attrs["min_count"] = min_count
    return out


def skill_series(model: xr.DataArray, obs: xr.DataArray, dims: tuple[str, ...],
                 mask: xr.DataArray | None = None, min_count: int = MIN_COUNT) -> xr.Dataset:
    """Collapse the spatial ``dims`` to get one score per time step.

    This answers *when* the model is wrong, and is the form used to show that
    a bias grows through the run (drift) rather than being present from the
    start (an initial-condition error).
    """
    if mask is not None:
        model = model.where(mask)
        obs = obs.where(mask)
    m, o = _pairwise_valid(model, obs)
    n = m.notnull().sum(dims)
    d = m - o

    bias = d.mean(dims)
    mse = (d**2).mean(dims)
    rmse = np.sqrt(mse)
    mm, om = m.mean(dims), o.mean(dims)
    sd_m, sd_o = m.std(dims, ddof=1), o.std(dims, ddof=1)
    cov = ((m - mm) * (o - om)).sum(dims) / (n - 1)

    out = xr.Dataset(
        {
            "n": n,
            "bias": bias,
            "rmse": rmse,
            "crmse": np.sqrt(np.maximum(mse - bias**2, 0.0)),
            "r": cov / (sd_m * sd_o),
            "mean_model": mm,
            "mean_obs": om,
            "sd_model": sd_m,
            "sd_obs": sd_o,
        }
    )
    enough = n >= min_count
    for v in out.data_vars:
        if v != "n":
            out[v] = out[v].where(enough)
    return out


# --------------------------------------------------------------------------
# Regional tables
# --------------------------------------------------------------------------


def regional_table(
    model: xr.DataArray,
    obs: xr.DataArray,
    region_masks: xr.Dataset,
    area: xr.DataArray | None = None,
    product: str = "",
    variable: str = "",
    min_count: int = MIN_COUNT,
) -> pd.DataFrame:
    """One row of scores per region, pooling all times and all cells in it.

    Parameters
    ----------
    area
        Cell areas.  When given, every statistic is area-weighted, so that a
        region made of cells of unequal size is not biased toward the small
        ones.  Weighting changes the numbers wherever the grid spacing varies
        across a region, which it does on a curvilinear ROMS grid.

    Notes
    -----
    Correlation here pools space and time together.  A high pooled ``r`` can
    come entirely from the spatial pattern being right even if the temporal
    evolution is wrong, which is why the notebook also reports ``skill_map``
    (temporal ``r`` per cell) and ``skill_series`` (spatial ``r`` per day).
    """
    rows = []
    for key in region_masks.data_vars:
        mask = region_masks[key]
        m = model.where(mask)
        o = obs.where(mask)
        if area is None:
            s = skill(m.values, o.values, min_count=min_count).as_dict()
        else:
            s = _weighted_skill(m, o, area, min_count=min_count)
        s["region"] = key
        s["region_label"] = mask.attrs.get("label", key)
        s["product"] = product
        s["variable"] = variable
        rows.append(s)

    df = pd.DataFrame(rows)
    cols = ["variable", "product", "region", "region_label", "n",
            "bias", "rmse", "crmse", "r", "sd_model", "sd_obs", "sd_ratio",
            "mean_model", "mean_obs"]
    return df[[c for c in cols if c in df.columns]]


def _weighted_skill(m: xr.DataArray, o: xr.DataArray, area: xr.DataArray,
                    min_count: int = MIN_COUNT) -> dict:
    """Area-weighted scores, with weights broadcast over any extra dims."""
    good = m.notnull() & o.notnull()
    w = area.broadcast_like(m).where(good)
    mm = m.where(good)
    oo = o.where(good)

    n = int(good.sum())
    if n < min_count:
        return {k: float("nan") for k in
                ("bias", "rmse", "crmse", "r", "sd_model", "sd_obs",
                 "sd_ratio", "mean_model", "mean_obs")} | {"n": n}

    W = float(w.sum())
    mean_m = float((mm * w).sum() / W)
    mean_o = float((oo * w).sum() / W)
    d = mm - oo
    bias = float((d * w).sum() / W)
    mse = float(((d**2) * w).sum() / W)
    rmse = float(np.sqrt(mse))
    var_m = float((((mm - mean_m) ** 2) * w).sum() / W)
    var_o = float((((oo - mean_o) ** 2) * w).sum() / W)
    cov = float(((mm - mean_m) * (oo - mean_o) * w).sum() / W)
    sd_m, sd_o = float(np.sqrt(var_m)), float(np.sqrt(var_o))
    return {
        "n": n,
        "bias": bias,
        "rmse": rmse,
        "crmse": float(np.sqrt(max(mse - bias**2, 0.0))),
        "r": cov / (sd_m * sd_o) if sd_m and sd_o else float("nan"),
        "sd_model": sd_m,
        "sd_obs": sd_o,
        "sd_ratio": sd_m / sd_o if sd_o else float("nan"),
        "mean_model": mean_m,
        "mean_obs": mean_o,
    }


# --------------------------------------------------------------------------
# Comparing an error against the observation's own uncertainty
# --------------------------------------------------------------------------


def error_vs_uncertainty(
    diff: xr.DataArray,
    obs_error: xr.DataArray,
    region_masks: xr.Dataset | None = None,
) -> pd.DataFrame:
    """How the model-observation difference compares with the product's own
    stated uncertainty.

    A difference smaller than the observation's error bar is not evidence
    that the model is wrong.  This returns, per region, the RMS difference,
    the mean stated uncertainty, their ratio, and the fraction of points
    where ``|diff|`` exceeds the stated 1-sigma uncertainty.  For a model
    that were perfect and an error estimate that were correct, that fraction
    would be about 0.32.
    """
    items = region_masks.data_vars if region_masks is not None else {"domain": None}
    rows = []
    for key in items:
        mask = region_masks[key] if region_masks is not None else None
        d = diff.where(mask) if mask is not None else diff
        e = obs_error.where(mask) if mask is not None else obs_error
        good = d.notnull() & e.notnull()
        n = int(good.sum())
        if n == 0:
            continue
        dd = d.where(good)
        ee = e.where(good)
        rows.append(
            {
                "region": key,
                "n": n,
                "rms_diff": float(np.sqrt((dd**2).mean())),
                "mean_obs_error": float(ee.mean()),
                "ratio": float(np.sqrt((dd**2).mean()) / ee.mean()),
                "frac_exceeding_1sigma": float((np.abs(dd) > ee).sum() / n),
            }
        )
    return pd.DataFrame(rows)
