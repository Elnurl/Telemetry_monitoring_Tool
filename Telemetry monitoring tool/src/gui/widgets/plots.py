from typing import Dict, List, Sequence
import pyqtgraph as pg
from PySide6.QtWidgets import QWidget, QVBoxLayout, QGridLayout
from PySide6.QtCore import Qt


class MultiChannelPlot(QWidget):
    def __init__(self, channels: List[str], time_window_sec: int = 60):
        super().__init__()
        self._plot = pg.PlotWidget()
        self._plot.addLegend()
        self._curves = {}
        self._threshold_lines = {}
        self._x = []
        self._y = {c: [] for c in channels}
        self._time_window_sec = int(time_window_sec)

        layout = QVBoxLayout()
        layout.addWidget(self._plot)
        self.setLayout(layout)

        self._colors = [
            "#1f77b4",
            "#ff7f0e",
            "#2ca02c",
            "#d62728",
            "#9467bd",
            "#8c564b",
        ]
        self._color_idx = 0
        for i, c in enumerate(channels):
            curve = self._plot.plot(name=c, pen=pg.mkPen(self._colors[i % len(self._colors)], width=2))
            self._curves[c] = curve

    def append(self, ts: float, values: Dict[str, float]):
        self._x.append(ts)
        cutoff = ts - max(5, self._time_window_sec)
        while len(self._x) > 0 and self._x[0] < cutoff:
            self._x.pop(0)
        for c, v in values.items():
            if c not in self._y:
                self.add_channel(c)
            self._y[c].append(v)
            while len(self._y[c]) > len(self._x):
                self._y[c].pop(0)
            # Align X to the length of this channel's Y to avoid length mismatch
            ylen = len(self._y[c])
            x_for_c = self._x[-ylen:] if ylen > 0 else []
            self._curves[c].setData(x_for_c, self._y[c])
        if len(self._x) > 1:
            self._plot.setXRange(self._x[-1] - self._time_window_sec, self._x[-1])

    def set_time_window(self, seconds: int):
        self._time_window_sec = max(5, int(seconds))
        if len(self._x) > 1:
            self._plot.setXRange(self._x[-1] - self._time_window_sec, self._x[-1])

    def add_channel(self, name: str):
        if name in self._curves:
            return
        self._y[name] = []
        color = self._colors[self._color_idx % len(self._colors)]
        self._color_idx += 1
        curve = self._plot.plot(name=name, pen=pg.mkPen(color, width=2))
        self._curves[name] = curve

    def set_threshold(self, channel_base: str, y: float) -> None:
        # One threshold line per base channel in this panel
        if channel_base in self._threshold_lines:
            self._threshold_lines[channel_base].setPos(y)
            return
        line = pg.InfiniteLine(angle=0, pos=y, pen=pg.mkPen('#888888', style=Qt.DashLine))
        self._plot.addItem(line)
        self._threshold_lines[channel_base] = line

    def clear_data(self) -> None:
        self._x = []
        for ch in list(self._y.keys()):
            self._y[ch] = []
        for curve in self._curves.values():
            curve.setData([], [])


class PlotGrid(QWidget):
    """Grid of MultiChannelPlot panels, one per group.

    If groups is empty, creates one panel per channel.
    """

    def __init__(self, groups: Dict[str, Sequence[str]] | None, all_channels: Sequence[str], time_window_sec: int = 60):
        super().__init__()
        self._layout = QGridLayout()
        self.setLayout(self._layout)

        if groups:
            items = list(groups.items())
        else:
            # Single panel with all channels by default
            items = [("All", list(all_channels))]

        self._panels = []
        self._panel_by_name: Dict[str, MultiChannelPlot] = {}
        # Mapping of panel name -> allowed base channel names (for routing)
        self._panel_channels: Dict[str, set] = {}
        self._thresholds = {}
        for idx, (name, chs) in enumerate(items):
            panel = MultiChannelPlot(list(chs), time_window_sec=time_window_sec)
            self._panels.append(panel)
            self._panel_by_name[name] = panel
            self._panel_channels[name] = set(chs)
            r, c = divmod(idx, 2)
            self._layout.addWidget(panel, r, c)

        self._index = items

    def append(self, ts: float, values: Dict[str, float]):
        # Route values to panels based on base channel grouping only (no per-source panel splitting).
        for name, panel in self._panel_by_name.items():
            allowed = self._panel_channels.get(name, set())
            if not allowed:
                continue
            subset: Dict[str, float] = {}
            for k, v in values.items():
                base = k.split(":", 1)[1] if ":" in k else k
                if base in allowed:
                    subset[k] = v
            if subset:
                panel.append(ts, subset)

    def set_time_window(self, seconds: int):
        for panel in self._panels:
            panel.set_time_window(seconds)

    def clear(self) -> None:
        for panel in self._panels:
            panel.clear_data()

    def add_panel(self, name: str, channels: Sequence[str]) -> None:
        if name in self._panel_by_name:
            return
        panel = MultiChannelPlot(list(channels))
        self._panels.append(panel)
        self._panel_by_name[name] = panel
        self._panel_channels[name] = set(channels)
        idx = len(self._panels) - 1
        r, c = divmod(idx, 2)
        self._layout.addWidget(panel, r, c)
        self._index.append((name, list(channels)))
        # apply thresholds for any known channels
        for ch in self._panel_channels[name]:
            if ch in self._thresholds:
                panel.set_threshold(ch, float(self._thresholds[ch]))

    def merge_channels(self, panel_name: str, channels: Sequence[str]) -> None:
        panel = self._panel_by_name.get(panel_name)
        if not panel:
            return
        for ch in channels:
            panel.add_channel(ch)
            self._panel_channels.setdefault(panel_name, set()).add(ch)
            if ch in self._thresholds:
                panel.set_threshold(ch, float(self._thresholds[ch]))

    def apply_thresholds(self, thr_map: Dict[str, float]) -> None:
        """Apply thresholds by base-channel across all panels."""
        self._thresholds = dict(thr_map)
        for name, panel in self._panel_by_name.items():
            allowed = self._panel_channels.get(name, set())
            for ch in allowed:
                if ch in self._thresholds:
                    panel.set_threshold(ch, float(self._thresholds[ch]))
