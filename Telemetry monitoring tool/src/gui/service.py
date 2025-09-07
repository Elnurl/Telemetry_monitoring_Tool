from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from PySide6.QtCore import QObject, QThread, Signal, Slot  # type: ignore

from src.telemetry.simulator import TelemetrySimulator
from src.telemetry.anomaly import EWMAZScoreDetector, RangeGuard
from src.telemetry.forecast import make_forecast_summary
from src.telemetry.model import assess
from .config import AppConfig
from pathlib import Path
import csv
from src.ingest.sources import file_tail, udp_json_stream


@dataclass
class AnomalyEvent:
    ts: float
    channel: str
    value: float
    z: float
    mean: float
    std: float


class StreamWorker(QObject):
    reading = Signal(float, dict)  # ts, values
    anomaly = Signal(object)       # AnomalyEvent or dict with assessment
    forecast = Signal(str, float, float)  # channel, threshold, eta_sec

    def __init__(self, cfg: AppConfig, log_csv_path: Optional[str] = "anomalies.csv"):
        super().__init__()
        self.cfg = cfg
        self._stop = False
        self._paused = False
        self._last_eta = {}

        # detectors and guards
        self.det = EWMAZScoreDetector(alpha=cfg.alpha, z_threshold=cfg.z_threshold)
        self.guards = {ch.name: RangeGuard(ch.min, ch.max) for ch in cfg.channels}

        # histories and windowing/logging config
        self.hist = {ch.name: [] for ch in cfg.channels}
        self.ts_hist = []
        self.window_sec = int(getattr(cfg, "window_sec", 60))
        self.group_by_source = bool(getattr(cfg, "group_by_source", False))
        self._csv_path = log_csv_path
        self._csv_file = None
        self._csv_writer = None

    def stop(self):
        self._stop = True

    @Slot(bool)
    def pause(self, value: bool):
        try:
            self._paused = bool(value)
        except Exception:
            self._paused = False

    # Live-update slots
    @Slot(float)
    def set_alpha(self, alpha: float):
        try:
            self.det.alpha = float(alpha)
        except Exception:
            pass

    @Slot(float)
    def set_z_threshold(self, z: float):
        try:
            self.cfg.z_threshold = float(z)
            # apply immediately to detector
            self.det.z_threshold = float(z)
        except Exception:
            pass

    @Slot(int)
    def set_window_sec(self, sec: int):
        try:
            self.window_sec = int(sec)
        except Exception:
            pass

    @Slot(bool)
    def set_group_by_source(self, enabled: bool):
        try:
            self.group_by_source = bool(enabled)
        except Exception:
            pass

    def _open_csv(self):
        if self._csv_path:
            p = Path(self._csv_path)
            if not p.parent.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
            self._csv_file = p.open("w", encoding="utf-8", newline="")
            self._csv_writer = csv.writer(self._csv_file)
            self._csv_writer.writerow(["ts", "channel", "value", "z", "mean", "std"])  # header

    def _close_csv(self):
        try:
            if self._csv_file:
                self._csv_file.close()
        except Exception:
            pass

    def run(self):
        import time
        # Select inputs: simulator (default) or configured sources
        inputs = []
        if getattr(self.cfg, "sources", None):
            for src in self.cfg.sources:
                t = src.get("type")
                if t == "file" and src.get("path"):
                    inputs.append((src.get("name", "file"), file_tail(src["path"])) )
                elif t == "udp":
                    inputs.append((src.get("name", "udp"), udp_json_stream(src.get("host", "0.0.0.0"), int(src.get("port", 9999)))))
        else:
            sim = TelemetrySimulator(channels=[c.name for c in self.cfg.channels], rate_hz=self.cfg.rate_hz)
            inputs.append(("sim", sim.stream()))

        self._open_csv()
        last_forecast = 0.0
        try:
            while not self._stop:
                for name, it in inputs:
                    try:
                        msg = next(it)
                    except StopIteration:
                        continue
                    except Exception:
                        continue

                    if hasattr(msg, "ts") and hasattr(msg, "values"):
                        ts = float(msg.ts)
                        values = dict(msg.values)
                    elif isinstance(msg, dict):
                        # Robustly parse dict message; skip bad values
                        try:
                            ts_val = msg.get("ts", None)
                            ts = float(ts_val) if ts_val is not None else time.time()
                        except Exception:
                            ts = time.time()
                        values = {}
                        for k, v in msg.items():
                            if k == "ts":
                                continue
                            try:
                                values[k] = float(v)
                            except Exception:
                                # skip non-numeric or malformed values
                                continue
                    else:
                        continue

                    self.ts_hist.append(ts)
                    # Trim by time window
                    cutoff = ts - max(10, int(self.window_sec))
                    while len(self.ts_hist) > 1 and self.ts_hist[0] < cutoff:
                        self.ts_hist.pop(0)
                    # Ensure per-channel histories don't exceed ts history length
                    max_len = len(self.ts_hist)
                    for _ch, _hist in self.hist.items():
                        while len(_hist) > max_len:
                            _hist.pop(0)
                    # Optionally prefix channel with source for grouping
                    if self.group_by_source:
                        prefixed = {f"{name}:{k}": float(v) for k, v in values.items()}
                        emit_values = prefixed
                    else:
                        emit_values = values
                    if not self._paused:
                        self.reading.emit(ts, emit_values)

                    for c, v in emit_values.items():
                        self.hist.setdefault(c, []).append(v)
                        # keep same length as ts_hist
                        while len(self.hist[c]) > len(self.ts_hist):
                            self.hist[c].pop(0)
                        if not self._paused:
                            res = self.det.update(c, v)
                            if abs(res.zscore) >= self.cfg.z_threshold:
                                base_name = c.split(":", 1)[1] if ":" in c else c
                                ch_cfg = next((cc for cc in self.cfg.channels if cc.name == base_name), None)
                                eta_for_ch = self._last_eta.get(c)
                                thr = ch_cfg.breach_threshold if ch_cfg else None
                                direction = (ch_cfg.breach_direction or "above") if ch_cfg else None
                                a = assess(abs(res.zscore), float(self.cfg.z_threshold), eta_for_ch, thr, direction)
                                ev = {
                                    "ts": ts,
                                    "channel": c,
                                    "value": v,
                                    "z": res.zscore,
                                    "mean": res.mean,
                                    "std": res.std,
                                    "severity": a.severity,
                                    "pvalue": a.pvalue,
                                    "eta_sec": eta_for_ch,
                                }
                                self.anomaly.emit(ev)
                                if self._csv_writer:
                                    try:
                                        # Support both dict payloads and dataclass events
                                        if isinstance(ev, dict):
                                            self._csv_writer.writerow([
                                                ev.get("ts"), ev.get("channel"), ev.get("value"), ev.get("z"), ev.get("mean"), ev.get("std")
                                            ])
                                        else:
                                            self._csv_writer.writerow([ev.ts, ev.channel, ev.value, ev.z, ev.mean, ev.std])
                                    except Exception:
                                        pass

                    if not self._paused and ts - last_forecast >= 5.0:
                        last_forecast = ts
                        # Choose channels for forecasting
                        if self.group_by_source:
                            # forecast per prefixed key; map thresholds by base channel name
                            forecast_keys = list(self.hist.keys())
                        else:
                            forecast_keys = [ch.name for ch in self.cfg.channels]

                        for key in forecast_keys:
                            try:
                                series = self.hist.get(key, [])
                                if len(series) < 30:
                                    continue
                                base_name = key.split(":", 1)[1] if ":" in key else key
                                # lookup channel config by base name
                                ch_cfg = next((c for c in self.cfg.channels if c.name == base_name), None)
                                seasonal_periods = 50 if base_name == "temp_c" else None
                                thr = ch_cfg.breach_threshold if ch_cfg else None
                                direction = (ch_cfg.breach_direction or "above") if ch_cfg else "above"
                                summ = make_forecast_summary(
                                    series,
                                    self.ts_hist[-len(series):],
                                    horizon=min(120, int(self.window_sec)),
                                    seasonal_periods=seasonal_periods,
                                    threshold=thr,
                                    direction=direction,
                                )
                                if summ.est_time_to_breach_sec is not None and summ.breach_threshold is not None:
                                    eta = float(summ.est_time_to_breach_sec)
                                    self._last_eta[key] = eta
                                    self.forecast.emit(key, float(summ.breach_threshold), eta)
                            except Exception:
                                # Forecasting should never crash the worker
                                continue
                # Yield a tiny bit to avoid tight-spin if inputs are idle
                time.sleep(0.001)
        finally:
            # Close CSV on exit
            self._close_csv()
