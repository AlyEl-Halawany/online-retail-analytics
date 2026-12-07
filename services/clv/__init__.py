"""CLV with BG/NBD and Gamma-Gamma, on a temporal holdout."""

from .compute import HORIZON_DAYS, MODEL_VERSION
from .service import run

__all__ = ["HORIZON_DAYS", "MODEL_VERSION", "run"]
