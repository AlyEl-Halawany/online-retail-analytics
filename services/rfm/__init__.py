"""RFM segmentation: deterministic quantile scoring and complete segment rules."""

from .compute import MODEL_VERSION, SEGMENT_RULES, score, segment
from .service import run

__all__ = ["MODEL_VERSION", "SEGMENT_RULES", "score", "segment", "run"]
