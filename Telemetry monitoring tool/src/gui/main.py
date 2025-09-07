from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QPushButton,
    QFileDialog,
    QLabel,
    QFormLayout,
    QSpinBox,
    QDoubleSpinBox,
    QInputDialog,
    QCheckBox,
)
from PySide6.QtCore import QThread, QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QSystemTrayIcon

from .config import load_config
from .service import StreamWorker, AnomalyEvent
from .widgets.plots import PlotGrid
from .widgets.anomalies import AnomalyTable
from .widgets.forecasts import ForecastTable

# Optional dark theme
try:
    import qdarkstyle  # type: ignore
except Exception:  # pragma: no cover
    qdarkstyle = None  # type: ignore


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Telemetry Monitoring Tool")
        self.cfg_path = Path("config.json") if Path("config.json").exists() else Path("config.example.json")
        self.cfg = load_config(str(self.cfg_path))

        # UI widgets
        # Start with a single plot panel by default (user can add more later)
        self.plot = PlotGrid(None, [c.name for c in self.cfg.channels], time_window_sec=self.cfg.window_sec)
        # Apply threshold overlays from config (by base channel name)
        thr_map = {c.name: c.breach_threshold for c in self.cfg.channels if getattr(c, 'breach_threshold', None) is not None}
        if thr_map:
            self.plot.apply_thresholds(thr_map)
        self.table = AnomalyTable()
        self.forecasts = ForecastTable()
        self.status = QLabel("Idle")

        # Buttons and controls
        self.btn_start = QPushButton("Start")
        self.btn_stop = QPushButton("Stop")
        self.btn_pause = QPushButton("Pause")
        self.btn_resume = QPushButton("Resume")
        self.btn_clear = QPushButton("Clear")
        self.btn_load = QPushButton("Load Config…")
        self.btn_add_plot = QPushButton("+ Add Plot")
        self.btn_merge = QPushButton("Merge Channels")
        self.btn_set_log = QPushButton("Set Log CSV…")
        self.btn_snapshot = QPushButton("Save Snapshot…")
        self.chk_group_by_source = QCheckBox("Group by Source")
        self.chk_group_by_source.setChecked(bool(getattr(self.cfg, "group_by_source", False)))
        self.chk_notify = QCheckBox("Notifications")
        self.chk_notify.setChecked(True)

        # System tray for desktop notifications
        self.tray = QSystemTrayIcon(QIcon(), self)
        self.tray.setVisible(True)

        # Left side layout
        self._left_layout = QVBoxLayout()
        self._left_layout.addWidget(self.plot)
        self._left_layout.addWidget(self.status)

        # Controls panel
        ctrl_form = QFormLayout()
        self.spin_window = QSpinBox()
        self.spin_window.setRange(5, 3600)
        self.spin_window.setValue(int(self.cfg.window_sec))
        ctrl_form.addRow("Time window (s)", self.spin_window)

        self.spin_alpha = QDoubleSpinBox()
        self.spin_alpha.setDecimals(3)
        self.spin_alpha.setRange(0.001, 1.0)
        self.spin_alpha.setSingleStep(0.005)
        self.spin_alpha.setValue(float(self.cfg.alpha))
        ctrl_form.addRow("EWMA alpha", self.spin_alpha)

        self.spin_z = QDoubleSpinBox()
        self.spin_z.setDecimals(2)
        self.spin_z.setRange(0.5, 10.0)
        self.spin_z.setSingleStep(0.1)
        self.spin_z.setValue(float(self.cfg.z_threshold))
        ctrl_form.addRow("Z threshold", self.spin_z)

        right = QVBoxLayout()
        right.addLayout(ctrl_form)
        right.addWidget(self.chk_group_by_source)
        right.addWidget(self.table)
        right.addWidget(self.forecasts)
        right.addWidget(self.btn_add_plot)
        right.addWidget(self.btn_merge)
        right.addWidget(self.btn_set_log)
        right.addWidget(self.btn_snapshot)
        right.addWidget(self.chk_notify)
        right.addWidget(self.btn_clear)
        right.addWidget(self.btn_start)
        right.addWidget(self.btn_pause)
        right.addWidget(self.btn_resume)
        right.addWidget(self.btn_stop)
        right.addWidget(self.btn_load)
        right.addStretch(1)

        central = QWidget()
        root = QHBoxLayout(central)
        root.addLayout(self._left_layout, 3)
        root.addLayout(right, 2)
        self.setCentralWidget(central)

        self._thread = None
        self._worker = None
        self._log_path = "anomalies.csv"
        self._settings = QSettings("TelemetryTool", "App")

        # Wire controls
        self.spin_window.valueChanged.connect(self.on_window_changed)
        self.spin_alpha.valueChanged.connect(self.on_alpha_changed)
        self.spin_z.valueChanged.connect(self.on_z_changed)
        # Wire buttons
        self.btn_start.clicked.connect(self.start_stream)
        self.btn_stop.clicked.connect(self.stop_stream)
        self.btn_load.clicked.connect(self.load_config_dialog)
        self.btn_add_plot.clicked.connect(self.add_plot_dialog)
        self.btn_merge.clicked.connect(self.merge_channels_dialog)
        self.btn_set_log.clicked.connect(self.set_log_csv)
        self.chk_group_by_source.toggled.connect(self.on_group_by_source)
        self.btn_snapshot.clicked.connect(self.on_snapshot)
        self.btn_clear.clicked.connect(self.on_clear)
        self.btn_pause.clicked.connect(self.on_pause)
        self.btn_resume.clicked.connect(self.on_resume)

    def start_stream(self) -> None:
        if self._worker:
            return
        self._thread = QThread()
        self._worker = StreamWorker(self.cfg, log_csv_path=self._log_path)
        # Apply current control values
        self._worker.set_window_sec(int(self.spin_window.value()))
        self._worker.set_alpha(float(self.spin_alpha.value()))
        self._worker.set_z_threshold(float(self.spin_z.value()))
        self._worker.set_group_by_source(bool(self.chk_group_by_source.isChecked()))
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.reading.connect(self.on_reading)
        self._worker.anomaly.connect(self.on_anomaly)
        self._worker.forecast.connect(self.on_forecast)
        self._thread.start()
        self.status.setText("Streaming…")
        # save UI prefs
        self._save_settings()

    def stop_stream(self) -> None:
        if self._worker:
            self._worker.stop()
            self._worker = None
        if self._thread:
            self._thread.quit()
            self._thread.wait(1000)
            self._thread = None
        self.status.setText("Stopped")
        # keep last prefs
        self._save_settings()

    def load_config_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open config", str(self.cfg_path.parent), "JSON Files (*.json)")
        if path:
            self.cfg_path = Path(path)
            self.cfg = load_config(path)
            self.stop_stream()
            # Rebuild plot panels using new groups/channels
            # Always start with a single panel after loading config; user can add more panels manually
            new_plot = PlotGrid(None, [c.name for c in self.cfg.channels], time_window_sec=self.cfg.window_sec)
            thr_map = {c.name: c.breach_threshold for c in self.cfg.channels if getattr(c, 'breach_threshold', None) is not None}
            if thr_map:
                new_plot.apply_thresholds(thr_map)
            # Replace widget in the left column
            self._left_layout.replaceWidget(self.plot, new_plot)
            self.plot.setParent(None)
            self.plot = new_plot
            # Update control defaults
            self.spin_window.setValue(int(self.cfg.window_sec))
            self.spin_alpha.setValue(float(self.cfg.alpha))
            self.spin_z.setValue(float(self.cfg.z_threshold))

    def on_reading(self, ts: float, values: dict) -> None:
        self.plot.append(ts, values)

    def on_anomaly(self, ev: AnomalyEvent) -> None:
        # ev may be a dataclass or a dict with extra fields
        try:
            if isinstance(ev, dict):
                self.table.add_row(
                    float(ev.get("ts", 0.0)),
                    str(ev.get("channel", "")),
                    float(ev.get("value", 0.0)),
                    float(ev.get("z", 0.0)),
                    float(ev.get("std", 0.0)),
                    str(ev.get("severity", "")),
                    float(ev.get("pvalue")) if ev.get("pvalue") is not None else None,
                    float(ev.get("eta_sec")) if ev.get("eta_sec") is not None else None,
                )
                # Desktop notification for critical severity
                try:
                    if self.chk_notify.isChecked() and str(ev.get("severity", "")).lower() == "critical":
                        ch = str(ev.get("channel", ""))
                        z = float(ev.get("z", 0.0))
                        val = float(ev.get("value", 0.0))
                        self.tray.showMessage(
                            "Critical anomaly",
                            f"{ch}: z={z:.2f}, value={val:.3f}",
                            QSystemTrayIcon.Critical,
                            5000,
                        )
                except Exception:
                    pass
            else:
                self.table.add_row(ev.ts, ev.channel, ev.value, ev.z, ev.std)
        except Exception:
            # fallback minimal
            try:
                self.table.add_row(ev.ts, ev.channel, ev.value, ev.z, ev.std)
            except Exception:
                pass

    def on_forecast(self, channel: str, threshold: float, eta_sec: float) -> None:
        msg = f"Forecast: {channel} reaches {threshold} in ~{eta_sec:.0f}s"
        if eta_sec is not None and eta_sec <= 15:
            self.status.setStyleSheet("color: orange; font-weight: bold;")
        else:
            self.status.setStyleSheet("")
        self.status.setText(msg)
        self.forecasts.upsert(channel, threshold, eta_sec)

    # Control handlers
    def on_window_changed(self, v: int) -> None:
        self.plot.set_time_window(int(v))
        if self._worker:
            self._worker.set_window_sec(int(v))

    def on_alpha_changed(self, v: float) -> None:
        if self._worker:
            self._worker.set_alpha(float(v))

    def on_z_changed(self, v: float) -> None:
        if self._worker:
            self._worker.set_z_threshold(float(v))

    def on_group_by_source(self, enabled: bool) -> None:
        if self._worker:
            self._worker.set_group_by_source(bool(enabled))

    # Plot management
    def add_plot_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "+ Add Plot", "Panel name:")
        if not ok or not name:
            return
        chans_csv, ok = QInputDialog.getText(self, "+ Add Plot", "Channels (comma-separated):")
        if not ok:
            return
        chans = [c.strip() for c in chans_csv.split(',') if c.strip()]
        if not chans:
            return
        self.plot.add_panel(name, chans)

    def merge_channels_dialog(self) -> None:
        target, ok = QInputDialog.getText(self, "Merge Channels", "Target panel name:")
        if not ok or not target:
            return
        chans_csv, ok = QInputDialog.getText(self, "Merge Channels", "Channels to add (comma-separated):")
        if not ok:
            return
        chans = [c.strip() for c in chans_csv.split(',') if c.strip()]
        if not chans:
            return
        self.plot.merge_channels(target, chans)

    def closeEvent(self, event):  # type: ignore[override]
        try:
            self.stop_stream()
        finally:
            super().closeEvent(event)

    def set_log_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Set anomalies log CSV", str(self.cfg_path.parent), "CSV Files (*.csv)")
        if path:
            self._log_path = path
            self._save_settings()

    # Settings
    def _save_settings(self) -> None:
        self._settings.setValue("window_sec", int(self.spin_window.value()))
        self._settings.setValue("alpha", float(self.spin_alpha.value()))
        self._settings.setValue("z", float(self.spin_z.value()))
        self._settings.setValue("group_by_source", bool(self.chk_group_by_source.isChecked()))
        self._settings.setValue("log_csv", self._log_path)
        self._settings.setValue("notify", bool(self.chk_notify.isChecked()))

    def _restore_settings(self) -> None:
        w = self._settings.value("window_sec")
        if w is not None:
            try:
                self.spin_window.setValue(int(w))
            except Exception:
                pass
        a = self._settings.value("alpha")
        if a is not None:
            try:
                self.spin_alpha.setValue(float(a))
            except Exception:
                pass
        z = self._settings.value("z")
        if z is not None:
            try:
                self.spin_z.setValue(float(z))
            except Exception:
                pass
        g = self._settings.value("group_by_source")
        if g is not None:
            try:
                self.chk_group_by_source.setChecked(bool(g in (True, 'true', '1', 1)))
            except Exception:
                pass
        p = self._settings.value("log_csv")
        if p:
            self._log_path = str(p)
        n = self._settings.value("notify")
        if n is not None:
            try:
                self.chk_notify.setChecked(bool(n in (True, 'true', '1', 1)))
            except Exception:
                pass

    # Extra controls
    def on_clear(self) -> None:
        try:
            self.table.table.setRowCount(0)
            self.forecasts.clear_rows()
            self.plot.clear()
        except Exception:
            pass

    def on_pause(self) -> None:
        if self._worker:
            try:
                self._worker.pause(True)
                self.status.setText("Paused")
            except Exception:
                pass

    def on_resume(self) -> None:
        if self._worker:
            try:
                self._worker.pause(False)
                self.status.setText("Streaming…")
            except Exception:
                pass

    def on_snapshot(self) -> None:
        try:
            from datetime import datetime
            from pathlib import Path
            pix = self.plot.grab()
            out_dir = Path("snapshots")
            out_dir.mkdir(parents=True, exist_ok=True)
            fname = out_dir / f"plot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            pix.save(str(fname))
            self.status.setText(f"Saved snapshot: {fname.name}")
        except Exception:
            pass


def main() -> None:
    app = QApplication(sys.argv)
    try:
        if qdarkstyle:
            app.setStyleSheet(qdarkstyle.load_stylesheet_pyside6())
    except Exception:
        pass
    win = MainWindow()
    # restore persisted settings after constructing widgets
    try:
        win._restore_settings()
    except Exception:
        pass
    win.resize(1200, 700)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
