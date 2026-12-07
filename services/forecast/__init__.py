"""Revenue forecasting as a surface, with seasonal naive as the reference."""

from .compute import CANDIDATES, HORIZONS, MODEL_VERSION
from .service import run

__all__ = ["CANDIDATES", "HORIZONS", "MODEL_VERSION", "run"]
