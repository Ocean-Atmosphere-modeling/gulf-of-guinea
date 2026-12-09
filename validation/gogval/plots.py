"""
Figures.

``apply_style()`` sets the rcParams once; everything below assumes it has been
called.  The conventions that matter scientifically:

* Signed fields (bias, phase difference) use a diverging colormap centred on
  zero, never on the data midpoint, so the sign of an error is readable at a
  glance and a mostly-positive field does not look balanced.
* Unsigned fields (RMSE, amplitude) use a perceptually uniform sequential map.
* Colour limits are symmetric percentiles, so one outlier cell cannot flatten
  the whole map.
* Every map states its own region and the number of samples behind it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

import matplotlib as mpl
import matplotlib.pyplot as plt


def apply_style(sizes=(8, 7, 6)) -> None:
    """Publication rcParams: role-mapped size ladder, open frame, 300 dpi."""
    base, secondary, tick = sizes
    mpl.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": base,
            "axes.labelsize": base,
            "axes.titlesize": base,
            "legend.fontsize": secondary,
            "xtick.labelsize": tick,
            "ytick.labelsize": tick,
            "axes.linewidth": 0.6,
            "xtick.direction": "out",
            "ytick.direction": "out",
            "xtick.major.size": 3,
            "ytick.major.size": 3,
            "xtick.major.width": 0.6,
            "ytick.major.width": 0.6,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": False,
            "legend.frameon": False,
            "figure.dpi": 150,
            "savefig.dpi": 300,
            "savefig.bbox": "tight",
            "axes.titleweight": "normal",
            "axes.titlelocation": "left",
            "lines.linewidth": 1.2,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
        }
    )


META_GREY = "#6b6b6b"


def _sym_limits(a, q: float = 99.0) -> float:
    """Symmetric colour limit at the ``q``-th percentile of |a|."""
    v = np.asarray(a, dtype="float64")
    v = v[np.isfinite(v)]
    if v.size == 0:
        return 1.0
    return float(np.percentile(np.abs(v), q)) or 1.0


def _seq_limits(a, lo: float = 2.0, hi: float = 98.0) -> tuple[float, float]:
    v = np.asarray(a, dtype="float64")
    v = v[np.isfinite(v)]
    if v.size == 0:
        return 0.0, 1.0
    return float(np.percentile(v, lo)), float(np.percentile(v, hi))


# --------------------------------------------------------------------------
# Maps
# --------------------------------------------------------------------------


def map_field(ax, lon, lat, field, *, diverging: bool = False, label: str = "",
              title: str = "", vmin=None, vmax=None, cmap=None, coast=True):
    """Draw one 2-D field on a lon/lat axis, with a colorbar.

    ``diverging=True`` centres the colour scale on zero, which is the only
    correct choice for a signed quantity such as bias.
    """
    f = np.squeeze(np.asarray(field))
    if f.ndim != 2:
        raise ValueError(
            f"map_field needs a 2-D field; got shape {np.shape(field)}. "
            "A singleton depth or time axis usually survives from the source "
            "product - drop it before plotting."
        )
    if diverging:
        v = vmax if vmax is not None else _sym_limits(f)
        vmin, vmax = -v, v
        cmap = cmap or "RdBu_r"
    else:
        if vmin is None or vmax is None:
            vmin, vmax = _seq_limits(f)
        cmap = cmap or "viridis"

    pc = ax.pcolormesh(np.asarray(lon), np.asarray(lat), f,
                       vmin=vmin, vmax=vmax, cmap=cmap, shading="auto", rasterized=True)
    if coast:
        _add_coast(ax)
    ax.set_title(title)
    ax.set_xlabel("longitude")
    ax.set_ylabel("latitude")
    ax.set_aspect("equal", adjustable="box")
    cb = ax.figure.colorbar(pc, ax=ax, shrink=0.85, pad=0.02)
    cb.set_label(label)
    cb.outline.set_visible(False)
    return pc


def _add_coast(ax):
    """Coastline, if cartopy is available; silently skipped if not."""
    try:
        import cartopy.feature as cfeature

        if hasattr(ax, "add_feature"):
            ax.add_feature(cfeature.COASTLINE, linewidth=0.4, edgecolor=META_GREY)
            ax.add_feature(cfeature.LAND, facecolor="0.92", zorder=0)
    except Exception:
        pass


#: How each skill field is drawn: (diverging?, colour limits, label, title).
_PANEL_SPEC = {
    "bias": dict(diverging=True, lim=None, label="bias [{u}]",
                 title="Bias (model - observation)"),
    "rmse": dict(diverging=False, lim=None, label="RMSE [{u}]", title="RMSE"),
    "crmse": dict(diverging=False, lim=None, label="centred RMSE [{u}]",
                  title="Centred RMSE"),
    "r": dict(diverging=False, lim=(0.0, 1.0), label="correlation r",
              title="Correlation in time"),
    "sd_ratio": dict(diverging=False, lim=(0.0, 2.0), label="sd(model) / sd(obs)",
                     title="Variability ratio"),
}


def skill_map_panel(skill_ds, lon, lat, *, variable: str, product: str,
                    units: str = "", figsize=(11, 3.3),
                    panels: tuple[str, ...] = ("bias", "rmse", "r")):
    """Three skill fields side by side on one row.

    The default set answers three different questions, none of which is
    sufficient alone: bias gives the offset, RMSE the total error, and r
    whether the temporal variability is in phase.

    ``panels`` exists because bias is not always informative.  When both
    fields have had their time mean removed - as sea level must, since the
    model's ``zeta`` and the altimeter's ``sla`` have different and unknowable
    reference levels - the bias is identically zero by construction, and
    plotting it shows only rounding noise.  Pass
    ``panels=("sd_ratio", "rmse", "r")`` in that case.
    """
    fig, axes = plt.subplots(1, len(panels), figsize=figsize,
                             constrained_layout=True)
    axes = np.atleast_1d(axes)

    for ax, key, letter in zip(axes, panels, "abcdef"):
        spec = _PANEL_SPEC[key]
        vmin, vmax = spec["lim"] if spec["lim"] else (None, None)
        map_field(ax, lon, lat, skill_ds[key], diverging=spec["diverging"],
                  vmin=vmin, vmax=vmax,
                  cmap="PuOr_r" if key == "sd_ratio" else None,
                  label=spec["label"].format(u=units),
                  title=f"{letter}  {spec['title']}")

    n = int(np.nanmax(np.asarray(skill_ds["n"])))
    fig.suptitle(f"{variable.upper()} against {product}   (up to n = {n} days per cell)",
                 x=0.01, ha="left")
    return fig, axes


# --------------------------------------------------------------------------
# Time series
# --------------------------------------------------------------------------


def series_panel(series_by_region: dict, *, variable: str, units: str,
                 which: str = "bias", figsize=(7, 3.2), ax=None):
    """One line per region: how a score evolves through the run.

    A bias that is flat is an offset inherited from the initial and boundary
    conditions; a bias that grows is model drift.  The distinction is the
    whole reason this plot exists.
    """
    if ax is None:
        fig, ax = plt.subplots(figsize=figsize, constrained_layout=True)
    else:
        fig = ax.figure

    for i, (key, ds) in enumerate(series_by_region.items()):
        y = ds[which]
        ax.plot(pd.to_datetime(ds["time"].values), np.asarray(y), label=key, lw=1.1)
    if which in ("bias",):
        ax.axhline(0.0, color=META_GREY, lw=0.6, zorder=0)
    ax.set_ylabel(f"{which} [{units}]")
    ax.set_xlabel("")
    ax.set_title(f"{variable.upper()} {which} by region")
    ax.margins(x=0.01)
    ax.legend(ncols=2, loc="best")
    for lab in ax.get_xticklabels():
        lab.set_rotation(30)
        lab.set_ha("right")
    return fig, ax


# --------------------------------------------------------------------------
# Taylor diagram
# --------------------------------------------------------------------------


def taylor_diagram(points: pd.DataFrame, *, ax=None, figsize=(5.0, 4.6),
                   title: str = "Model skill"):
    """Taylor diagram from a frame with ``sd_ratio``, ``r`` and ``label``.

    Radius is the model standard deviation normalised by the observed one;
    azimuth is the correlation.  The distance from the reference point at
    (1, r=1) is the normalised centred RMSE, so one glance separates "too
    smooth" (radius < 1) from "out of phase" (large angle).
    """
    if ax is None:
        fig = plt.figure(figsize=figsize)
        ax = fig.add_subplot(111, projection="polar")
    else:
        fig = ax.figure

    ax.set_thetamin(0)
    ax.set_thetamax(90)
    rmax = max(1.6, float(np.nanmax(points["sd_ratio"])) * 1.15)
    ax.set_ylim(0, rmax)

    # Correlation gridlines along the azimuth.
    rticks = [0.0, 0.2, 0.4, 0.6, 0.8, 0.9, 0.95, 0.99, 1.0]
    ax.set_thetagrids(np.degrees(np.arccos(rticks)), labels=[f"{t:g}" for t in rticks])
    ax.text(np.radians(45), rmax * 1.18, "correlation", ha="center", va="center",
            fontsize=mpl.rcParams["legend.fontsize"], color=META_GREY)

    # Arcs of constant centred RMSE about the reference point.
    th = np.linspace(0, np.pi / 2, 200)
    for c in (0.25, 0.5, 0.75, 1.0, 1.25):
        x = 1 + c * np.cos(th)
        y = c * np.sin(th)
        rr = np.hypot(x, y)
        tt = np.arctan2(y, x)
        keep = rr <= rmax
        ax.plot(tt[keep], rr[keep], color="0.85", lw=0.5, zorder=0)

    ax.plot(0, 1.0, "k*", ms=9, zorder=5)
    ax.annotate("observation", xy=(0, 1.0), xytext=(np.radians(6), 1.12),
                fontsize=mpl.rcParams["legend.fontsize"], color=META_GREY)

    for _, row in points.iterrows():
        r = float(row["r"])
        if not np.isfinite(r):
            continue
        ax.plot(np.arccos(np.clip(r, -1, 1)), float(row["sd_ratio"]),
                "o", ms=5, label=str(row["label"]))

    ax.set_rlabel_position(100)
    ax.set_ylabel("normalised standard deviation", labelpad=22)
    ax.set_title(title, pad=18)
    ax.legend(loc="upper right", bbox_to_anchor=(1.38, 1.05))
    return fig, ax


# --------------------------------------------------------------------------
# Profiles
# --------------------------------------------------------------------------


def profile_panel(depth, bias, rmse, n, *, variable: str, units: str,
                  figsize=(5.6, 4.2), max_depth: float = 1000.0):
    """Bias and RMSE as a function of depth, with the sample count beside them."""
    fig, axes = plt.subplots(1, 3, figsize=figsize, sharey=True, constrained_layout=True)
    d = np.asarray(depth)

    axes[0].plot(np.asarray(bias), d, lw=1.3)
    axes[0].axvline(0, color=META_GREY, lw=0.6, zorder=0)
    axes[0].set_xlabel(f"bias [{units}]")
    axes[0].set_ylabel("depth [m]")
    axes[0].set_title("a  Bias")

    axes[1].plot(np.asarray(rmse), d, lw=1.3, color="C1")
    axes[1].set_xlabel(f"RMSE [{units}]")
    axes[1].set_title("b  RMSE")

    axes[2].plot(np.asarray(n), d, lw=1.0, color=META_GREY)
    axes[2].set_xlabel("matchups")
    axes[2].set_title("c  Sample size")

    axes[0].set_ylim(max_depth, 0)
    fig.suptitle(f"{variable} error against in-situ profiles", x=0.01, ha="left")
    return fig, axes


# --------------------------------------------------------------------------
# Tides
# --------------------------------------------------------------------------


def cotidal_map(ax, lon, lat, amplitude, phase, *, constituent: str,
                phase_step: int = 30, label_levels: bool = True):
    r"""Co-amplitude shading with co-phase contours, the standard tidal chart.

    Phase is circular, so contouring it directly draws a spurious line along
    the 360-to-0 seam wherever the phase passes through north.  Each co-phase
    line is therefore drawn separately, as the zero crossing of
    :math:`\sin(\varphi - \theta)` restricted to the half-plane where
    :math:`\cos(\varphi - \theta) > 0`.  That picks out exactly the points
    where :math:`\varphi = \theta` and nothing else: the seam of the shifted
    field always falls in the masked-out half-plane, so it can never be
    contoured.
    """
    pc = map_field(ax, lon, lat, amplitude, diverging=False,
                   label="amplitude [m]", title=f"{constituent} co-tidal chart")

    ph = np.radians(np.asarray(phase, dtype="float64"))
    X = np.asarray(lon)
    Y = np.asarray(lat)

    for theta in np.arange(0, 360, phase_step):
        d = ph - np.radians(float(theta))
        with np.errstate(invalid="ignore"):
            s = np.sin(d)
            c = np.cos(d)
        # Keep only the half-plane containing the level; elsewhere the field
        # is undefined for this level and must not be crossed by a contour.
        s = np.where(c > 0, s, np.nan)
        if not np.isfinite(s).any():
            continue
        try:
            cs = ax.contour(X, Y, s, levels=[0.0], colors="k", linewidths=0.4)
        except Exception:
            continue
        if label_levels and theta % (2 * phase_step) == 0:
            try:
                ax.clabel(cs, cs.levels, fmt=lambda _v, _t=theta: f"{int(_t)}", fontsize=5)
            except Exception:
                pass
    return pc


def constants_scatter(df: pd.DataFrame, *, figsize=(7.2, 3.3)):
    """Model vs observed amplitude and phase, one marker per station/constituent.

    Expects columns ``amplitude_model``, ``amplitude_obs``, ``phase_model``,
    ``phase_obs``, ``constituent`` and ``station``.
    """
    fig, axes = plt.subplots(1, 2, figsize=figsize, constrained_layout=True)
    for cn, sub in df.groupby("constituent"):
        axes[0].plot(sub["amplitude_obs"], sub["amplitude_model"], "o", ms=5, label=cn)
        axes[1].plot(sub["phase_obs"], sub["phase_model"], "o", ms=5, label=cn)

    lim = float(np.nanmax([df["amplitude_obs"].max(), df["amplitude_model"].max()])) * 1.1
    axes[0].plot([0, lim], [0, lim], color=META_GREY, lw=0.6, zorder=0)
    axes[0].set_xlabel("observed amplitude [m]")
    axes[0].set_ylabel("model amplitude [m]")
    axes[0].set_title("a  Amplitude")
    axes[0].margins(0.05)

    axes[1].plot([0, 360], [0, 360], color=META_GREY, lw=0.6, zorder=0)
    axes[1].set_xlabel("observed phase [deg]")
    axes[1].set_ylabel("model phase [deg]")
    axes[1].set_title("b  Greenwich phase lag")
    axes[1].set_xlim(0, 360)
    axes[1].set_ylim(0, 360)
    axes[1].legend(ncols=2, loc="upper left")
    return fig, axes
