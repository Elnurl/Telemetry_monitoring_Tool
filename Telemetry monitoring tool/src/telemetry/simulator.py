from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import Dict, Iterable, Iterator, List, Optional


@dataclass
class TelemetryPoint:
    ts: float
    values: Dict[str, float]


class TelemetrySimulator:
    """Simple synthetic telemetry generator.

    Channels:
      - battery_v: slow drift and random ripple
      - temp_c: diurnal-like sinusoid + noise
      - gyro_x: zero-mean jitter + occasional spike
    """

    def __init__(
        self,
        channels: Optional[List[str]] = None,
        rate_hz: float = 5.0,
        seed: Optional[int] = 42,
    ) -> None:
        self.channels = channels or ["battery_v", "temp_c", "gyro_x"]
        self.period_s = 1.0 / max(rate_hz, 1e-6)
        self.rng = random.Random(seed)
        self._t0 = time.time()
        self._tick = 0

    def _gen(self, t: float) -> Dict[str, float]:
        r = self.rng
        vals: Dict[str, float] = {}

        if "battery_v" in self.channels:
            base = 28.0 - 0.0005 * t  # slight decay
            ripple = 0.05 * math.sin(t / 15.0) + r.gauss(0, 0.01)
            vals["battery_v"] = base + ripple

        if "temp_c" in self.channels:
            base = 20.0 + 5.0 * math.sin(t / 60.0)
            noise = r.gauss(0, 0.2)
            vals["temp_c"] = base + noise

        if "gyro_x" in self.channels:
            jitter = r.gauss(0, 0.02)
            spike = 0.0
            if self._tick % 200 == 0 and self._tick > 0 and r.random() < 0.3:
                spike = r.choice([-1.0, 1.0]) * (0.2 + r.random() * 0.3)
            vals["gyro_x"] = jitter + spike

        return vals

    def stream(self, duration_sec: Optional[float] = None) -> Iterator[TelemetryPoint]:
        start = time.time()
        while True:
            now = time.time()
            t = now - self._t0
            values = self._gen(t)
            self._tick += 1
            yield TelemetryPoint(ts=now, values=values)

            if duration_sec is not None and (now - start) >= duration_sec:
                return

            # sleep to maintain rate
            to_sleep = self.period_s - (time.time() - now)
            if to_sleep > 0:
                time.sleep(to_sleep)
