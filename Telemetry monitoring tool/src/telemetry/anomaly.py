from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional


@dataclass
class AnomalyResult:
    mean: float
    std: float
    zscore: float
    is_anomaly: bool


class EWMAZScoreDetector:
    """Streaming anomaly detector using EWMA for mean and variance.

    - Keeps running estimates per channel.
    - Flags if |z| >= z_threshold and std is above a small epsilon.

    Suitable for spikes and shifts. For drifts, adjust alpha or use trend-aware models.
    """

    def __init__(self, alpha: float = 0.05, z_threshold: float = 3.0, eps: float = 1e-6):
        self.alpha = alpha
        self.z_threshold = z_threshold
        self.eps = eps
        self._state: Dict[str, Dict[str, float]] = {}

    def update(self, channel: str, x: float) -> AnomalyResult:
        st = self._state.get(channel)
        a = self.alpha
        if st is None:
            mean = x
            var = 0.0
        else:
            mean_prev = st["mean"]
            var_prev = st["var"]
            mean = (1 - a) * mean_prev + a * x
            # EW variance of residuals (Welford-like EW update)
            resid = x - mean_prev
            var = (1 - a) * var_prev + a * (resid * resid)
        std = max(var, 0.0) ** 0.5
        z = 0.0 if std < self.eps else (x - mean) / max(std, self.eps)
        is_anom = abs(z) >= self.z_threshold and std >= self.eps
        self._state[channel] = {"mean": mean, "var": var}
        return AnomalyResult(mean=mean, std=std, zscore=z, is_anomaly=is_anom)


class RangeGuard:
    """Simple range validator to catch saturation or impossible values."""

    def __init__(self, min_val: Optional[float] = None, max_val: Optional[float] = None):
        self.min_val = min_val
        self.max_val = max_val

    def check(self, x: float) -> bool:
        if self.min_val is not None and x < self.min_val:
            return True
        if self.max_val is not None and x > self.max_val:
            return True
        return False
