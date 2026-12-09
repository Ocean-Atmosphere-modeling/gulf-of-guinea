"""
``gogval`` - validation helpers for the Gulf of Guinea ROMS configuration.

The modules split along the stages of a validation:

``config``    paths, the run being validated, the observation registry
``model``     loading the ROMS output streams
``regions``   dynamic-region masks for spatial averaging
``obs``       downloading and caching observations
``regrid``    putting observations and model on a common grid
``metrics``   correlation, RMSE, bias and their decompositions
``matchup``   along-track and profile matchups
``tides``     harmonic analysis and comparison of tidal constants
``plots``     figures

Nothing here is specific to one run: point :data:`gogval.config.RUN` at
another cycle and the same notebook validates that one.
"""

from . import config, metrics, model, regions, regrid  # noqa: F401

__all__ = ["config", "metrics", "model", "regions", "regrid",
           "obs", "matchup", "tides", "plots"]

__version__ = "0.1.0"
