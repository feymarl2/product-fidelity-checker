"""Product Fidelity Checker: rendered frame vs. product photo (offline)."""

from .core import PairResult, compare, extract_product, save_diff_image, score_pair

__all__ = ["PairResult", "compare", "extract_product", "save_diff_image",
           "score_pair"]
__version__ = "1.0.0"
