#!/usr/bin/env python3
"""
MNM Avionics: ESC Analyzer Pro
Standalone Real-Time Telemetry & Data Science Suite for Hobbywing Platinum V5 ESCs.
Listens strictly on UDP 5056. Zero data loss, unrounded precision, MATLAB-grade plotting.
"""

import os
import sys
import csv
import json
import math
import time
import socket
import queue
from bisect import bisect_left
from pathlib import Path
from datetime import datetime, timezone
from collections import deque

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal, pyqtSlot, QMutex, QMutexLocker
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QGroupBox, QLabel, QPushButton, QTabWidget, QListWidget, QFileDialog,
    QFrame, QProgressBar, QScrollArea, QStackedWidget, QTableWidget,
    QTableWidgetItem, QHeaderView, QSizePolicy, QCheckBox
)

try:
    import pyqtgraph as pg
except ImportError:
    print("CRITICAL: 'pyqtgraph' is required for real-time data science plotting.")
    print("Run: pip install pyqtgraph")
    sys.exit(1)

# ==========================================
# CONSTANTS & CONFIGURATION
# ==========================================
UDP_LISTEN_PORT = 5056
LOG_DIR = Path(os.path.expanduser("~")) / "Documents" / "ESC_FlightData_Logs"
os.makedirs(LOG_DIR, exist_ok=True)

# Matches ESC_TIMEOUT_S = 1.5 in esc_forwarder.py
DROPOUT_GAP_THRESHOLD_S = 1.5

pg.setConfigOption("background", "#0d1117")
pg.setConfigOption("foreground", "#cbd5e1")
pg.setConfigOptions(antialias=True)

# MATLAB Dark-Theme Scientific ColorOrder (ESC 1 Blue & ESC 2 Orange-Red first)
MATLAB_COLORS = [
    "#38BDF8",  # MATLAB Sky Blue (ESC 1)
    "#D95319",  # MATLAB Orange-Red (ESC 2)
    "#EDB120",  # MATLAB Gold
    "#7E2F8E",  # MATLAB Purple
    "#77AC30",  # MATLAB Green
    "#4DBEEE",  # MATLAB Cyan
    "#A2142F",  # MATLAB Crimson
    "#0072BD",  # MATLAB Classic Blue
    "#FB923C",  # Bright Tangerine
    "#A78BFA",  # Soft Violet
    "#2DD4BF",  # Teal
    "#F472B6",  # Rose Pink
    "#FACC15",  # Bright Yellow
    "#4ADE80",  # Mint
    "#60A5FA",  # Cornflower
    "#94A3B8",  # Slate
]

CSV_COLUMNS = [
    "Timestamp_UTC",
    "Packet_Seq",
    "Forwarder_Timestamp",
    "Trigger_ESC",
    "Active_ESCs",
    "ESC1_Connected", "ESC1_Serial", "ESC1_RPM", "ESC1_Voltage_V", "ESC1_Current_A",
    "ESC1_Power_W", "ESC1_Consumed_mAh", "ESC1_Temp_C", "ESC1_Status",
    "ESC1_Thr_In", "ESC1_Thr_Out", "ESC1_Motor_On", "ESC1_RSV", "ESC1_CRC16", "ESC1_Frames_OK",
    "ESC2_Connected", "ESC2_Serial", "ESC2_RPM", "ESC2_Voltage_V", "ESC2_Current_A",
    "ESC2_Power_W", "ESC2_Consumed_mAh", "ESC2_Temp_C", "ESC2_Status",
    "ESC2_Thr_In", "ESC2_Thr_Out", "ESC2_Motor_On", "ESC2_RSV", "ESC2_CRC16", "ESC2_Frames_OK",
    "Seq_Gap",
]

TEXT_SERIAL_COLUMNS = {"ESC1_Serial", "ESC2_Serial"}
NON_Y_AXIS_COLUMNS = {"Forwarder_Timestamp", "ESC1_Serial", "ESC2_Serial"}

COLUMN_UNITS = {
    "ESC1_RPM": "RPM",
    "ESC2_RPM": "RPM",
    "ESC1_Voltage_V": "V",
    "ESC2_Voltage_V": "V",
    "ESC1_Current_A": "A",
    "ESC2_Current_A": "A",
    "ESC1_Power_W": "W",
    "ESC2_Power_W": "W",
    "ESC1_Consumed_mAh": "mAh",
    "ESC2_Consumed_mAh": "mAh",
    "ESC1_Temp_C": "°C",
    "ESC2_Temp_C": "°C",
    "ESC1_Thr_In": "%",
    "ESC2_Thr_In": "%",
    "ESC1_Thr_Out": "%",
    "ESC2_Thr_Out": "%",
}


# ==========================================
# SAFE TYPE CONVERTERS & MATLAB PLOT HELPERS
# ==========================================
def _safe_int(val, default: int = 0) -> int:
    if val is None:
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def _safe_float(val, default: float = 0.0) -> float:
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _safe_bool(val, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes")
    return default


def _safe_str(val, default: str = "") -> str:
    if val is None:
        return default
    return str(val)


class MatlabItemSample(pg.graphicsItems.LegendItem.ItemSample):
    """Classic MATLAB legend sample: clean solid horizontal line with NO dot."""
    def paint(self, p, *args):
        opts = self.item.opts
        p.setRenderHint(p.Antialiasing)
        pen = pg.mkPen(opts.get("pen"))
        p.setPen(pen)
        p.drawLine(0, 11, 24, 11)


def add_matlab_legend(plot_widget: pg.PlotWidget, offset=(12, 12)):
    """Attaches a LegendItem using MatlabItemSample (clean lines only, no legend dots)."""
    plot_item = plot_widget.getPlotItem()
    if plot_item.legend is not None:
        if plot_item.legend.scene() is not None:
            plot_item.legend.scene().removeItem(plot_item.legend)
        plot_item.legend = None
    legend = pg.LegendItem(offset=offset)
    legend.sampleType = MatlabItemSample
    legend.setParentItem(plot_item.vb)
    plot_item.legend = legend
    return legend


def apply_matlab_plot_style(plot_widget: pg.PlotWidget):
    """Applies classic MATLAB 'box on', crisp axes ticks without SI prefix distortion, grid, and '+' cursor."""
    plot_widget.setBackground("#0d1117")
    plot_widget.setCursor(Qt.CrossCursor)
    plot_item = plot_widget.getPlotItem()
    plot_item.showGrid(x=True, y=True, alpha=0.28)

    axis_pen = pg.mkPen("#475569", width=1.1)
    text_pen = pg.mkPen("#cbd5e1")
    for side in ("bottom", "left", "top", "right"):
        plot_item.showAxis(side, True)
        ax = plot_item.getAxis(side)
        ax.setPen(axis_pen)
        ax.setTextPen(text_pen)
        ax.enableAutoSIPrefix(False)
        if side in ("top", "right"):
            ax.setStyle(showValues=False)


class MatlabCrosshairOverlay:
    """
    Unified MATLAB-style '+' crosshair used identically on BOTH Live and Historical graphs:
      - Full-span vertical & horizontal dashed crosshair lines
      - Projection dots & coordinate badges pinned directly on the X-axis and Y-axis
      - Highlighted sample dots on every plotted curve at the active X timestamp
    """
    def __init__(self, plot_widget: pg.PlotWidget):
        self.plot_widget = plot_widget
        self.plot_item = plot_widget.getPlotItem()

        crosshair_pen = pg.mkPen("#94a3b8", width=1.0, style=Qt.DashLine)
        self.v_line = pg.InfiniteLine(angle=90, movable=False, pen=crosshair_pen)
        self.h_line = pg.InfiniteLine(angle=0, movable=False, pen=crosshair_pen)

        self.axis_dots = pg.ScatterPlotItem(
            size=8,
            symbol="o",
            pen=pg.mkPen("#ffffff", width=1.4),
            brush=pg.mkBrush("#38bdf8"),
        )

        self.curve_dots = pg.ScatterPlotItem(
            size=9,
            symbol="o",
            pen=pg.mkPen("#ffffff", width=1.5),
            brush=pg.mkBrush("#38bdf8"),
        )

        self.x_badge = pg.TextItem(
            text="",
            color="#e6edf3",
            anchor=(0.5, 1.0),
            fill=pg.mkBrush(15, 23, 42, 235),
            border=pg.mkPen("#38bdf8", width=1),
        )
        self.y_badge = pg.TextItem(
            text="",
            color="#e6edf3",
            anchor=(0.0, 0.5),
            fill=pg.mkBrush(15, 23, 42, 235),
            border=pg.mkPen("#38bdf8", width=1),
        )

        self.v_line.setZValue(90)
        self.h_line.setZValue(90)
        self.curve_dots.setZValue(95)
        self.axis_dots.setZValue(100)
        self.x_badge.setZValue(105)
        self.y_badge.setZValue(105)

        self.attach()

    def attach(self):
        """Re-attaches overlay items after plot_widget.clear()."""
        self.hide()
        for item in (self.v_line, self.h_line, self.axis_dots, self.curve_dots, self.x_badge, self.y_badge):
            if item not in self.plot_item.items:
                self.plot_item.addItem(item, ignoreBounds=True)

    def hide(self):
        self.v_line.setVisible(False)
        self.h_line.setVisible(False)
        self.axis_dots.setData([], [])
        self.curve_dots.setData([], [])
        self.x_badge.setVisible(False)
        self.y_badge.setVisible(False)

    def update(self, cursor_x: float, cursor_y: float, x_label_txt: str, y_label_txt: str, curve_points: list):
        """
        Updates '+' crosshair lines, X/Y axis projection dots & badges, and curve sample dots.
        curve_points: list of (px, py, hex_color)
        """
        (xmin, _xmax), (ymin, _ymax) = self.plot_item.viewRange()

        self.v_line.setPos(cursor_x)
        self.v_line.setVisible(True)
        self.h_line.setPos(cursor_y)
        self.h_line.setVisible(True)

        self.axis_dots.setData(
            x=[cursor_x, xmin],
            y=[ymin, cursor_y],
        )

        self.x_badge.setText(f" {x_label_txt} ")
        self.x_badge.setPos(cursor_x, ymin)
        self.x_badge.setVisible(True)

        self.y_badge.setText(f" {y_label_txt} ")
        self.y_badge.setPos(xmin, cursor_y)
        self.y_badge.setVisible(True)

        if curve_points:
            spots = [
                {
                    "pos": (px, py),
                    "brush": pg.mkBrush(color),
                    "pen": pg.mkPen("#ffffff", width=1.5),
                    "size": 9,
                }
                for px, py, color in curve_points
            ]
            self.curve_dots.setData(spots)
        else:
            self.curve_dots.setData([], [])


# ==========================================
# 1. ZERO-LOSS DATA ACQUISITION & DISK I/O
# ==========================================
class CsvRecordingManager(QThread):
    """Consumer Thread: Writes every queued telemetry packet with batch draining, session tokens, and fsync."""
    status_updated = pyqtSignal(int, bool, str, int)

    def __init__(self, data_queue: queue.Queue):
        super().__init__()
        self.data_queue = data_queue
        self.is_recording = False
        self.session_id = 0
        self.sample_count = 0
        self.current_file = None
        self.csv_writer = None
        self.filepath = None
        self._last_ui_emit = 0.0
        self._last_recorded_seq = None
        self._last_recorded_fwd_ts = None

    def run(self):
        while True:
            try:
                cmd, payload = self.data_queue.get(timeout=0.05)
            except queue.Empty:
                continue

            should_exit = self._handle_item(cmd, payload)
            self.data_queue.task_done()
            if should_exit:
                break

            while True:
                try:
                    b_cmd, b_payload = self.data_queue.get_nowait()
                except queue.Empty:
                    break
                should_exit = self._handle_item(b_cmd, b_payload)
                self.data_queue.task_done()
                if should_exit:
                    return

    def _handle_item(self, cmd, payload) -> bool:
        if cmd == "START":
            req_session = int(payload) if payload is not None else (self.session_id + 1)
            if not self.is_recording:
                self._start_new_file(req_session)
        elif cmd == "STOP":
            if self.is_recording:
                self._close_file()
            else:
                self.status_updated.emit(self.session_id, False, "NOT RECORDING", 0)
        elif cmd == "DATA":
            if self.is_recording and self.csv_writer and self.current_file:
                self._write_sample(payload)
        elif cmd == "SHUTDOWN":
            if self.is_recording:
                self._close_file()
            return True
        return False

    def _start_new_file(self, session_id: int):
        self.session_id = session_id
        filename = f"{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.csv"
        self.filepath = LOG_DIR / filename
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            self.current_file = open(self.filepath, "w", newline="", encoding="utf-8")
            self.csv_writer = csv.writer(self.current_file)
            self.csv_writer.writerow(CSV_COLUMNS)
            self.current_file.flush()
            os.fsync(self.current_file.fileno())
            self.is_recording = True
            self.sample_count = 0
            self._last_recorded_seq = None
            self._last_recorded_fwd_ts = None
            self._last_ui_emit = time.monotonic()
            self.status_updated.emit(self.session_id, True, filename, self.sample_count)
        except Exception as exc:
            self.is_recording = False
            self.current_file = None
            self.csv_writer = None
            print(f"[ERROR] Could not create CSV: {exc}", file=sys.stderr)
            self.status_updated.emit(self.session_id, False, f"FILE ERROR: {exc}", 0)

    def _write_sample(self, pkt: dict):
        if not isinstance(pkt, dict):
            return

        e1 = pkt.get("esc1") or {}
        e2 = pkt.get("esc2") or {}

        seq = _safe_int(pkt.get("seq"), 0)
        fwd_ts = _safe_float(pkt.get("timestamp"), 0.0)

        if self._last_recorded_seq is not None and seq > 0:
            if seq > self._last_recorded_seq + 1:
                seq_gap = seq - self._last_recorded_seq - 1
            elif seq < self._last_recorded_seq:
                seq_gap = -1
            elif (
                seq == 1
                and self._last_recorded_seq == 1
                and self._last_recorded_fwd_ts is not None
                and fwd_ts > 0.0
                and fwd_ts != self._last_recorded_fwd_ts
            ):
                seq_gap = -1
            else:
                seq_gap = 0
        else:
            seq_gap = 0

        if seq > 0:
            self._last_recorded_seq = seq
            if fwd_ts > 0.0:
                self._last_recorded_fwd_ts = fwd_ts

        v1 = _safe_float(e1.get("voltage"), 0.0)
        a1 = _safe_float(e1.get("current"), 0.0)
        pwr1 = v1 * a1

        v2 = _safe_float(e2.get("voltage"), 0.0)
        a2 = _safe_float(e2.get("current"), 0.0)
        pwr2 = v2 * a2

        timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        try:
            self.csv_writer.writerow([
                timestamp_utc,
                seq,
                fwd_ts,
                _safe_int(pkt.get("trigger_esc"), 0),
                _safe_int(pkt.get("active_escs"), 0),
                _safe_bool(e1.get("connected"), False),
                _safe_str(e1.get("serial"), ""),
                _safe_int(e1.get("rpm"), 0),
                v1,
                a1,
                pwr1,
                _safe_float(e1.get("total_mah"), 0.0),
                _safe_int(e1.get("temp"), 0),
                _safe_int(e1.get("status"), 0),
                _safe_int(e1.get("thr_in"), 0),
                _safe_int(e1.get("thr_out"), 0),
                _safe_int(e1.get("motor_on"), 0),
                _safe_int(e1.get("rsv"), 0),
                _safe_int(e1.get("crc16"), 0),
                _safe_int(e1.get("frames_ok"), 0),
                _safe_bool(e2.get("connected"), False),
                _safe_str(e2.get("serial"), ""),
                _safe_int(e2.get("rpm"), 0),
                v2,
                a2,
                pwr2,
                _safe_float(e2.get("total_mah"), 0.0),
                _safe_int(e2.get("temp"), 0),
                _safe_int(e2.get("status"), 0),
                _safe_int(e2.get("thr_in"), 0),
                _safe_int(e2.get("thr_out"), 0),
                _safe_int(e2.get("motor_on"), 0),
                _safe_int(e2.get("rsv"), 0),
                _safe_int(e2.get("crc16"), 0),
                _safe_int(e2.get("frames_ok"), 0),
                seq_gap,
            ])
            self.sample_count += 1

            now_mono = time.monotonic()
            if self.sample_count % 25 == 0 or (now_mono - self._last_ui_emit) >= 0.25:
                self.current_file.flush()
                os.fsync(self.current_file.fileno())
                self._last_ui_emit = now_mono
                self.status_updated.emit(self.session_id, True, os.path.basename(self.filepath), self.sample_count)
        except Exception as exc:
            print(f"[ERROR] CSV write error: {exc}", file=sys.stderr)

    def _close_file(self):
        final_count = self.sample_count
        closed_session = self.session_id
        self.is_recording = False
        if self.current_file:
            try:
                self.current_file.flush()
                os.fsync(self.current_file.fileno())
                self.current_file.close()
            except Exception as exc:
                print(f"[ERROR] CSV close error: {exc}", file=sys.stderr)
        self.current_file = None
        self.csv_writer = None
        self.status_updated.emit(closed_session, False, "NOT RECORDING", final_count)

    def stop_thread(self):
        self.data_queue.put(("SHUTDOWN", None))
        self.wait()


class EscReceiverThread(QThread):
    """Producer Thread: Zero-delay UDP listener with 1 MB OS buffer, burst drain & corruption detection."""
    data_received = pyqtSignal(dict)
    link_status = pyqtSignal(bool)
    packet_corrupted = pyqtSignal(int, str)

    def __init__(self, record_queue: queue.Queue):
        super().__init__()
        self.record_queue = record_queue
        self.running = True
        self.connected = False
        self.corrupt_count = 0

    def _process_raw_datagram(self, raw: bytes):
        try:
            packet = json.loads(raw)
            if (
                not isinstance(packet, dict)
                or not isinstance(packet.get("esc1"), dict)
                or not isinstance(packet.get("esc2"), dict)
            ):
                raise ValueError("Invalid ESC telemetry JSON schema")
        except Exception as exc:
            self.corrupt_count += 1
            self.packet_corrupted.emit(self.corrupt_count, str(exc))
            return

        if not self.connected:
            self.connected = True
            self.link_status.emit(True)

        self.record_queue.put_nowait(("DATA", packet))
        self.data_received.emit(packet)

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
        sock.bind(("0.0.0.0", UDP_LISTEN_PORT))

        while self.running:
            sock.settimeout(0.5)
            try:
                raw, _ = sock.recvfrom(65536)
            except socket.timeout:
                if self.connected:
                    self.connected = False
                    self.link_status.emit(False)
                continue
            except Exception:
                continue

            self._process_raw_datagram(raw)

            sock.setblocking(False)
            try:
                while self.running:
                    try:
                        extra_raw, _ = sock.recvfrom(65536)
                    except BlockingIOError:
                        break
                    self._process_raw_datagram(extra_raw)
            except Exception:
                pass
            finally:
                sock.setblocking(True)

        sock.close()

    def stop(self):
        self.running = False
        self.wait()


# ==========================================
# 2. UI/UX WIDGETS & TABS
# ==========================================
class VisualGauge(QWidget):
    """Professional UI Data Gauge with Visual Progress Bar."""
    def __init__(self, label_text, max_val, unit=""):
        super().__init__()
        self.max_val = max_val
        self.unit = unit

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        top_layout = QHBoxLayout()
        self.lbl_name = QLabel(label_text)
        self.lbl_name.setStyleSheet("color: #a0aec0; font-size: 13px; font-weight: bold;")

        self.lbl_val = QLabel(f"0 {unit}")
        self.lbl_val.setAlignment(Qt.AlignRight)
        self.lbl_val.setStyleSheet("color: #38bdf8; font-size: 16px; font-weight: bold;")

        top_layout.addWidget(self.lbl_name)
        top_layout.addWidget(self.lbl_val)

        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, max_val)
        self.bar.setFixedHeight(6)
        self.set_color("#38bdf8")

        layout.addLayout(top_layout)
        layout.addWidget(self.bar)

    def set_color(self, hex_color):
        self.bar.setStyleSheet(f"""
            QProgressBar {{ background-color: #21262d; border-radius: 3px; }}
            QProgressBar::chunk {{ background-color: {hex_color}; border-radius: 3px; }}
        """)

    def update_val(self, val, warn_thresh=None, danger_thresh=None):
        self.lbl_val.setText(f"{val} {self.unit}")
        self.bar.setValue(int(min(max(val, 0), self.max_val)))

        if danger_thresh is not None and val >= danger_thresh:
            self.set_color("#f85149")
            self.lbl_val.setStyleSheet("color: #f85149; font-size: 16px; font-weight: bold;")
        elif warn_thresh is not None and val >= warn_thresh:
            self.set_color("#EDB120")
            self.lbl_val.setStyleSheet("color: #EDB120; font-size: 16px; font-weight: bold;")
        else:
            self.set_color("#38bdf8")
            self.lbl_val.setStyleSheet("color: #38bdf8; font-size: 16px; font-weight: bold;")


class DualEscLivePlot(QFrame):
    """MATLAB-Style Real-Time Dual-ESC Plot Card with Gap Breaking & '+' Axis Crosshair."""
    def __init__(self, title, unit, plot_len=1000):
        super().__init__()
        self.title = title
        self.unit = unit
        self.setStyleSheet("""
            QFrame {
                background-color: #0d1117;
                border: 1px solid #30363d;
                border-radius: 6px;
            }
        """)
        self.setFixedHeight(450)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.e1_x = deque(maxlen=plot_len)
        self.e1_y = deque(maxlen=plot_len)
        self.e2_x = deque(maxlen=plot_len)
        self.e2_y = deque(maxlen=plot_len)
        self._dirty = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        self.plot = pg.PlotWidget(title=f"{title} ({unit})" if unit else title)
        apply_matlab_plot_style(self.plot)
        self.plot.setLabel("left", unit if unit else "Value")
        self.plot.setLabel("bottom", "Elapsed Time (s)")
        add_matlab_legend(self.plot, offset=(12, 12))
        self.plot.setMouseEnabled(x=False, y=True)

        self.curve_e1 = self.plot.plot(
            pen=pg.mkPen("#38bdf8", width=2.0),
            symbol="o",
            symbolSize=4,
            symbolPen="#38bdf8",
            symbolBrush="#38bdf8",
            connect="finite",
            name=f"ESC 1 {title}"
        )
        self.curve_e2 = self.plot.plot(
            pen=pg.mkPen("#D95319", width=2.0),
            symbol="o",
            symbolSize=4,
            symbolPen="#D95319",
            symbolBrush="#D95319",
            connect="finite",
            name=f"ESC 2 {title}"
        )

        self.crosshair = MatlabCrosshairOverlay(self.plot)
        self.mouse_proxy = pg.SignalProxy(
            self.plot.scene().sigMouseMoved,
            rateLimit=60,
            slot=self._on_mouse_moved
        )
        layout.addWidget(self.plot)

    def push_esc1(self, t_sec: float, val: float):
        self.e1_x.append(t_sec)
        self.e1_y.append(val)
        self._dirty = True

    def push_esc2(self, t_sec: float, val: float):
        self.e2_x.append(t_sec)
        self.e2_y.append(val)
        self._dirty = True

    def insert_gap(self, t_sec: float, break_e1: bool = True, break_e2: bool = True):
        if break_e1 and len(self.e1_y) > 0 and not math.isnan(self.e1_y[-1]):
            self.e1_x.append(t_sec)
            self.e1_y.append(float("nan"))
            self._dirty = True
        if break_e2 and len(self.e2_y) > 0 and not math.isnan(self.e2_y[-1]):
            self.e2_x.append(t_sec)
            self.e2_y.append(float("nan"))
            self._dirty = True

    def flush_if_dirty(self):
        if self._dirty and self.isVisible():
            self.refresh_now()

    def refresh_now(self):
        self._dirty = False
        self.curve_e1.setData(list(self.e1_x), list(self.e1_y), connect="finite")
        self.curve_e2.setData(list(self.e2_x), list(self.e2_y), connect="finite")

    @staticmethod
    def _nearest_finite_point(xs, ys, target_x: float):
        if not xs:
            return None
        idx = bisect_left(xs, target_x)
        best = None
        best_dist = float("inf")
        for cand in range(max(0, idx - 2), min(len(xs), idx + 3)):
            if not math.isnan(ys[cand]):
                d = abs(xs[cand] - target_x)
                if d < best_dist:
                    best_dist = d
                    best = (xs[cand], ys[cand])
        return best

    def _on_mouse_moved(self, evt):
        if not self.isVisible():
            return
        pos = evt[0]
        if not self.plot.sceneBoundingRect().contains(pos):
            self.crosshair.hide()
            return

        mouse_point = self.plot.plotItem.vb.mapSceneToView(pos)
        cursor_x = mouse_point.x()
        cursor_y = mouse_point.y()

        pts = []
        p1 = self._nearest_finite_point(list(self.e1_x), list(self.e1_y), cursor_x)
        if p1 is not None:
            pts.append((p1[0], p1[1], "#38bdf8"))
        p2 = self._nearest_finite_point(list(self.e2_x), list(self.e2_y), cursor_x)
        if p2 is not None:
            pts.append((p2[0], p2[1], "#D95319"))

        self.crosshair.update(
            cursor_x=cursor_x,
            cursor_y=cursor_y,
            x_label_txt=f"{cursor_x:.2f} s",
            y_label_txt=f"{cursor_y:.4g}" + (f" {self.unit}" if self.unit else ""),
            curve_points=pts,
        )


class LiveDashboardTab(QWidget):
    """Real-Time Data Science Dashboard with Zero-Drop Ingestion & 60 FPS Render Coalescing."""
    PARAM_SPECS = [
        ("rpm", "Motor Speed", "RPM", True),
        ("current", "Phase Current", "A", False),
        ("temp", "ESC Temperature", "°C", False),
        ("voltage", "Pack Voltage", "V", False),
        ("power", "Input Power", "W", False),
        ("total_mah", "Consumed Capacity", "mAh", False),
        ("thr_in", "Throttle Input", "%", False),
        ("thr_out", "Throttle Output", "%", False),
        ("motor_on", "Motor On State", "flag", False),
        ("status", "ESC Status Code", "code", False),
        ("frames_ok", "Valid Frames OK", "cnt", False),
        ("rsv", "Reserved Byte", "raw", False),
        ("crc16", "Packet CRC16", "raw", False),
    ]

    def __init__(self, main_window):
        super().__init__()
        self.mw = main_window
        self.plot_len = 1000
        self.param_buttons = {}
        self.param_plots = {}
        self._t0_mono = None
        self._last_seq = None
        self._last_fwd_ts = None
        self._last_ok1 = None
        self._last_ok2 = None
        self._dropped_total = 0
        self._corrupted_total = 0
        self._latest_snapshot = None
        self._ui_dirty = False
        self.build_ui()

        self._render_timer = QTimer(self)
        self._render_timer.setInterval(16)
        self._render_timer.timeout.connect(self._flush_render)
        self._render_timer.start()

    def _elapsed_now(self) -> float:
        now = time.monotonic()
        if self._t0_mono is None:
            self._t0_mono = now
        return now - self._t0_mono

    def build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # -- 1. TOP ESC SUMMARY CARDS (All Parameters Visible) --
        panel_layout = QHBoxLayout()
        panel_layout.setSpacing(12)

        # ESC 1 Panel
        self.grp_esc1 = QGroupBox("ESC 1 — PORT (LEFT MOTOR) | OFFLINE")
        self.grp_esc1.setStyleSheet(
            "QGroupBox { border: 1px solid #30363d; border-radius: 6px; padding-top: 15px; "
            "font-weight: bold; color: #38bdf8; background-color: #161b22; }"
        )
        l_vbox = QVBoxLayout(self.grp_esc1)
        self.g1_rpm = VisualGauge("Motor Speed", 10000, "RPM")
        self.g1_amp = VisualGauge("Phase Current", 260, "A")
        self.g1_tmp = VisualGauge("ESC Temperature", 120, "°C")
        self.lbl_e1_pwr = QLabel("Power: 0.0 W | Voltage: 0.0 V | Consumed: 0.0 mAh")
        self.lbl_e1_pwr.setStyleSheet("color: #c9d1d9; font-size: 13px; font-weight: bold; margin-top: 4px;")
        self.lbl_e1_meta = QLabel(
            "Serial: 00000000 | Motor: 0 | Thr In/Out: 0/0% | Status: 0x00 | OK: 0 | RSV: 0 | CRC: 0x0000"
        )
        self.lbl_e1_meta.setStyleSheet("color: #8b949e; font-size: 12px; font-weight: bold;")
        l_vbox.addWidget(self.g1_rpm)
        l_vbox.addWidget(self.g1_amp)
        l_vbox.addWidget(self.g1_tmp)
        l_vbox.addWidget(self.lbl_e1_pwr)
        l_vbox.addWidget(self.lbl_e1_meta)

        # ESC 2 Panel
        self.grp_esc2 = QGroupBox("ESC 2 — STARBOARD (RIGHT MOTOR) | OFFLINE")
        self.grp_esc2.setStyleSheet(
            "QGroupBox { border: 1px solid #30363d; border-radius: 6px; padding-top: 15px; "
            "font-weight: bold; color: #D95319; background-color: #161b22; }"
        )
        r_vbox = QVBoxLayout(self.grp_esc2)
        self.g2_rpm = VisualGauge("Motor Speed", 10000, "RPM")
        self.g2_amp = VisualGauge("Phase Current", 260, "A")
        self.g2_tmp = VisualGauge("ESC Temperature", 120, "°C")
        self.lbl_e2_pwr = QLabel("Power: 0.0 W | Voltage: 0.0 V | Consumed: 0.0 mAh")
        self.lbl_e2_pwr.setStyleSheet("color: #c9d1d9; font-size: 13px; font-weight: bold; margin-top: 4px;")
        self.lbl_e2_meta = QLabel(
            "Serial: 00000000 | Motor: 0 | Thr In/Out: 0/0% | Status: 0x00 | OK: 0 | RSV: 0 | CRC: 0x0000"
        )
        self.lbl_e2_meta.setStyleSheet("color: #8b949e; font-size: 12px; font-weight: bold;")
        r_vbox.addWidget(self.g2_rpm)
        r_vbox.addWidget(self.g2_amp)
        r_vbox.addWidget(self.g2_tmp)
        r_vbox.addWidget(self.lbl_e2_pwr)
        r_vbox.addWidget(self.lbl_e2_meta)

        panel_layout.addWidget(self.grp_esc1)
        panel_layout.addWidget(self.grp_esc2)
        layout.addLayout(panel_layout)

        # -- 2. USER-FRIENDLY MULTI-ROW PARAMETER SELECTOR MATRIX --
        selector_bar = QFrame()
        selector_bar.setStyleSheet(
            "background-color: #161b22; border: 1px solid #30363d; border-radius: 6px;"
        )
        sb_vbox = QVBoxLayout(selector_bar)
        sb_vbox.setContentsMargins(12, 8, 12, 8)
        sb_vbox.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)

        self.lbl_sel_header = QLabel("📊 REAL-TIME GRAPH PARAMETERS (1 Active):")
        self.lbl_sel_header.setStyleSheet("color: #e6edf3; font-weight: bold; font-size: 13px; border: none;")
        header_row.addWidget(self.lbl_sel_header)

        btn_core = QPushButton("Core 5")
        btn_all = QPushButton("Select All")
        btn_clear = QPushButton("Clear")
        for qb in (btn_core, btn_all, btn_clear):
            qb.setCursor(Qt.PointingHandCursor)
            qb.setStyleSheet("""
                QPushButton {
                    background-color: #21262d; color: #c9d1d9; border: 1px solid #30363d;
                    padding: 4px 10px; border-radius: 4px; font-weight: bold; font-size: 11px;
                }
                QPushButton:hover { border-color: #58a6ff; color: #ffffff; }
            """)
        btn_core.clicked.connect(lambda: self._apply_preset({"rpm", "current", "temp", "voltage", "power"}))
        btn_all.clicked.connect(lambda: self._apply_preset(set(self.param_buttons.keys())))
        btn_clear.clicked.connect(lambda: self._apply_preset(set()))

        header_row.addWidget(btn_core)
        header_row.addWidget(btn_all)
        header_row.addWidget(btn_clear)
        header_row.addStretch()

        self.lbl_pkt_meta = QLabel("Seq: 0 | Dropped: 0 | Corrupt: 0 | Trigger: -- | Active ESCs: 0")
        self.lbl_pkt_meta.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: bold; border: none;")
        header_row.addWidget(self.lbl_pkt_meta)
        header_row.addSpacing(12)

        legend_hint = QLabel("● ESC 1 (Blue)  ● ESC 2 (Orange)")
        legend_hint.setStyleSheet("color: #8b949e; font-size: 12px; font-weight: bold; border: none;")
        header_row.addWidget(legend_hint)
        sb_vbox.addLayout(header_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        cols = 7

        for idx, (key, label, unit, default_on) in enumerate(self.PARAM_SPECS):
            btn_text = f"✓ {label} ({unit})" if default_on else f"{label} ({unit})"
            btn = QPushButton(btn_text)
            btn.setProperty("base_label", f"{label} ({unit})")
            btn.setCheckable(True)
            btn.setChecked(default_on)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet("""
                QPushButton {
                    background-color: #0d1117; color: #8b949e; border: 1px solid #30363d;
                    padding: 6px 10px; border-radius: 5px; font-weight: bold; font-size: 12px;
                    text-align: center;
                }
                QPushButton:hover { border-color: #58a6ff; color: #e6edf3; }
                QPushButton:checked {
                    background-color: #1f6feb; color: #ffffff; border: 1px solid #79c0ff;
                }
            """)
            btn.toggled.connect(self._sync_visible_plots)
            grid.addWidget(btn, idx // cols, idx % cols)
            self.param_buttons[key] = btn

        sb_vbox.addLayout(grid)
        layout.addWidget(selector_bar)

        # -- 3. SCROLLABLE MULTI-GRAPH CONTAINER --
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setStyleSheet("background-color: transparent;")

        self.plots_container = QWidget()
        self.plots_layout = QVBoxLayout(self.plots_container)
        self.plots_layout.setContentsMargins(0, 0, 4, 0)
        self.plots_layout.setSpacing(12)

        for key, label, unit, default_on in self.PARAM_SPECS:
            card = DualEscLivePlot(label, unit, plot_len=self.plot_len)
            card.setVisible(default_on)
            self.plots_layout.addWidget(card)
            self.param_plots[key] = card

        self.lbl_no_plot = QLabel("Select at least one parameter button above to display its real-time dual-ESC graph.")
        self.lbl_no_plot.setAlignment(Qt.AlignCenter)
        self.lbl_no_plot.setStyleSheet("color: #8b949e; font-size: 14px; padding: 30px;")
        self.lbl_no_plot.setVisible(False)
        self.plots_layout.addWidget(self.lbl_no_plot)
        self.plots_layout.addStretch(1)

        self.scroll_area.setWidget(self.plots_container)
        layout.addWidget(self.scroll_area, stretch=1)

    def _apply_preset(self, active_keys: set):
        for key, btn in self.param_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(key in active_keys)
            btn.blockSignals(False)
        self._sync_visible_plots()

    def _sync_visible_plots(self):
        active_count = 0
        for key, btn in self.param_buttons.items():
            visible = btn.isChecked()
            base_label = btn.property("base_label")
            btn.setText(f"✓ {base_label}" if visible else base_label)
            card = self.param_plots[key]
            card.setVisible(visible)
            if visible:
                card.refresh_now()
                active_count += 1

        self.lbl_sel_header.setText(f"📊 REAL-TIME GRAPH PARAMETERS ({active_count} Active):")
        self.lbl_no_plot.setVisible(active_count == 0)

    def _refresh_pkt_meta_label(self, seq: int, trig_label: str, active_escs: int):
        self.lbl_pkt_meta.setText(
            f"Seq: {seq} | Dropped: {self._dropped_total} | Corrupt: {self._corrupted_total} | "
            f"Trigger: {trig_label} | Active ESCs: {active_escs}"
        )
        if self._corrupted_total > 0 or self._dropped_total > 0:
            self.lbl_pkt_meta.setStyleSheet("color: #f85149; font-size: 12px; font-weight: bold; border: none;")
        else:
            self.lbl_pkt_meta.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: bold; border: none;")

    @pyqtSlot(int, str)
    def on_corrupted_packet(self, total_corrupt: int, _reason: str):
        self._corrupted_total = total_corrupt
        t_sec = self._elapsed_now()
        for card in self.param_plots.values():
            card.insert_gap(t_sec, break_e1=True, break_e2=True)
        self._refresh_pkt_meta_label(self._last_seq or 0, "CORRUPT", 0)

    def on_link_dropout(self):
        t_sec = self._elapsed_now()
        for card in self.param_plots.values():
            card.insert_gap(t_sec, break_e1=True, break_e2=True)

    def update_ui(self, pkt: dict):
        if not isinstance(pkt, dict):
            return

        t_sec = self._elapsed_now()
        seq = _safe_int(pkt.get("seq"), 0)
        fwd_ts = _safe_float(pkt.get("timestamp"), 0.0)
        trig = _safe_int(pkt.get("trigger_esc"), 0)
        active_escs = _safe_int(pkt.get("active_escs"), 0)
        trig_label = {0: "Keepalive", 1: "ESC 1", 2: "ESC 2"}.get(trig, str(trig))

        if self._last_seq is not None and seq > 0:
            is_one_pkt_restart = (
                seq == 1
                and self._last_seq == 1
                and self._last_fwd_ts is not None
                and fwd_ts > 0.0
                and fwd_ts != self._last_fwd_ts
            )
            if seq > self._last_seq + 1:
                self._dropped_total += (seq - self._last_seq - 1)
                for card in self.param_plots.values():
                    card.insert_gap(t_sec, break_e1=True, break_e2=True)
            elif seq < self._last_seq or is_one_pkt_restart:
                self._dropped_total += max(0, seq - 1)
                self._last_ok1 = None
                self._last_ok2 = None
                for card in self.param_plots.values():
                    card.insert_gap(t_sec, break_e1=True, break_e2=True)
        if seq > 0:
            self._last_seq = seq
            if fwd_ts > 0.0:
                self._last_fwd_ts = fwd_ts

        e1 = pkt.get("esc1") or {}
        e2 = pkt.get("esc2") or {}

        ser1 = _safe_str(e1.get("serial"), "00000000")
        rpm1 = _safe_int(e1.get("rpm"), 0)
        v1 = _safe_float(e1.get("voltage"), 0.0)
        a1 = _safe_float(e1.get("current"), 0.0)
        tmp1 = _safe_int(e1.get("temp"), 0)
        mah1 = _safe_float(e1.get("total_mah"), 0.0)
        pwr1 = v1 * a1
        st1 = _safe_int(e1.get("status"), 0)
        ti1 = _safe_int(e1.get("thr_in"), 0)
        to1 = _safe_int(e1.get("thr_out"), 0)
        mo1 = _safe_int(e1.get("motor_on"), 0)
        rsv1 = _safe_int(e1.get("rsv"), 0)
        crc1 = _safe_int(e1.get("crc16"), 0)
        ok1 = _safe_int(e1.get("frames_ok"), 0)
        e1_active = (rpm1 > 0 or v1 > 0.0 or a1 > 0.0 or ti1 > 0 or to1 > 0 or mo1 > 0)
        conn1 = _safe_bool(e1.get("connected"), (e1_active or ok1 > 0))

        ser2 = _safe_str(e2.get("serial"), "00000000")
        rpm2 = _safe_int(e2.get("rpm"), 0)
        v2 = _safe_float(e2.get("voltage"), 0.0)
        a2 = _safe_float(e2.get("current"), 0.0)
        tmp2 = _safe_int(e2.get("temp"), 0)
        mah2 = _safe_float(e2.get("total_mah"), 0.0)
        pwr2 = v2 * a2
        st2 = _safe_int(e2.get("status"), 0)
        ti2 = _safe_int(e2.get("thr_in"), 0)
        to2 = _safe_int(e2.get("thr_out"), 0)
        mo2 = _safe_int(e2.get("motor_on"), 0)
        rsv2 = _safe_int(e2.get("rsv"), 0)
        crc2 = _safe_int(e2.get("crc16"), 0)
        ok2 = _safe_int(e2.get("frames_ok"), 0)
        e2_active = (rpm2 > 0 or v2 > 0.0 or a2 > 0.0 or ti2 > 0 or to2 > 0 or mo2 > 0)
        conn2 = _safe_bool(e2.get("connected"), (e2_active or ok2 > 0))

        vals_e1 = {
            "rpm": rpm1, "current": a1, "temp": tmp1, "voltage": v1, "power": pwr1,
            "total_mah": mah1, "thr_in": ti1, "thr_out": to1, "motor_on": mo1,
            "status": st1, "frames_ok": ok1, "rsv": rsv1, "crc16": crc1,
        }
        vals_e2 = {
            "rpm": rpm2, "current": a2, "temp": tmp2, "voltage": v2, "power": pwr2,
            "total_mah": mah2, "thr_in": ti2, "thr_out": to2, "motor_on": mo2,
            "status": st2, "frames_ok": ok2, "rsv": rsv2, "crc16": crc2,
        }

        if not conn1:
            self._last_ok1 = None
            for card in self.param_plots.values():
                card.insert_gap(t_sec, break_e1=True, break_e2=False)
        else:
            e1_has_fresh = (
                (trig == 1)
                or (ok1 > 0 and (self._last_ok1 is None or ok1 != self._last_ok1))
                or (trig == 0 and ok1 == 0 and e1_active)
            )
            if ok1 > 0:
                self._last_ok1 = ok1
            if e1_has_fresh:
                for key, card in self.param_plots.items():
                    card.push_esc1(t_sec, vals_e1[key])

        if not conn2:
            self._last_ok2 = None
            for card in self.param_plots.values():
                card.insert_gap(t_sec, break_e1=False, break_e2=True)
        else:
            e2_has_fresh = (
                (trig == 2)
                or (ok2 > 0 and (self._last_ok2 is None or ok2 != self._last_ok2))
                or (trig == 0 and ok2 == 0 and e2_active)
            )
            if ok2 > 0:
                self._last_ok2 = ok2
            if e2_has_fresh:
                for key, card in self.param_plots.items():
                    card.push_esc2(t_sec, vals_e2[key])

        self._latest_snapshot = (
            seq, trig_label, active_escs,
            conn1, ser1, rpm1, v1, a1, tmp1, mah1, pwr1, st1, ti1, to1, mo1, rsv1, crc1, ok1,
            conn2, ser2, rpm2, v2, a2, tmp2, mah2, pwr2, st2, ti2, to2, mo2, rsv2, crc2, ok2,
        )
        self._ui_dirty = True

    def _flush_render(self):
        if not self._ui_dirty or self._latest_snapshot is None:
            return
        self._ui_dirty = False

        (
            seq, trig_label, active_escs,
            conn1, ser1, rpm1, v1, a1, tmp1, mah1, pwr1, st1, ti1, to1, mo1, rsv1, crc1, ok1,
            conn2, ser2, rpm2, v2, a2, tmp2, mah2, pwr2, st2, ti2, to2, mo2, rsv2, crc2, ok2,
        ) = self._latest_snapshot

        self._refresh_pkt_meta_label(seq, trig_label, active_escs)

        self.grp_esc1.setTitle(f"ESC 1 — PORT (LEFT MOTOR) | {'ONLINE' if conn1 else 'OFFLINE'}")
        self.g1_rpm.update_val(rpm1)
        self.g1_amp.update_val(a1, warn_thresh=80, danger_thresh=120)
        self.g1_tmp.update_val(tmp1, warn_thresh=75, danger_thresh=95)
        self.lbl_e1_pwr.setText(f"Power: {pwr1} W | Voltage: {v1} V | Consumed: {mah1} mAh")
        self.lbl_e1_meta.setText(
            f"Serial: {ser1} | Motor: {mo1} | Thr In/Out: {ti1}/{to1}% | "
            f"Status: 0x{st1:02X} | OK: {ok1} | RSV: {rsv1} | CRC: 0x{crc1:04X}"
        )

        self.grp_esc2.setTitle(f"ESC 2 — STARBOARD (RIGHT MOTOR) | {'ONLINE' if conn2 else 'OFFLINE'}")
        self.g2_rpm.update_val(rpm2)
        self.g2_amp.update_val(a2, warn_thresh=80, danger_thresh=120)
        self.g2_tmp.update_val(tmp2, warn_thresh=75, danger_thresh=95)
        self.lbl_e2_pwr.setText(f"Power: {pwr2} W | Voltage: {v2} V | Consumed: {mah2} mAh")
        self.lbl_e2_meta.setText(
            f"Serial: {ser2} | Motor: {mo2} | Thr In/Out: {ti2}/{to2}% | "
            f"Status: 0x{st2:02X} | OK: {ok2} | RSV: {rsv2} | CRC: 0x{crc2:04X}"
        )

        for card in self.param_plots.values():
            card.flush_if_dirty()


class AnalyticsTab(QWidget):
    """Historical Data Science Tab with Identical MATLAB '+' Axis Crosshair, Dots & Exact Gap Detection."""
    def __init__(self):
        super().__init__()
        self.loaded_data = {}
        self.is_integer_col = {}
        self.raw_text_data = {}
        self.timestamps = []
        self.elapsed_seconds = []
        self.use_elapsed_x = True
        self.cumulative_link_gaps = []
        self.cumulative_e1_offline = []
        self.cumulative_e2_offline = []
        self.active_x_axis = []
        self.active_row_indices = []
        # Each entry: (param, color, raw_series, row_to_plot_y)
        self.plotted_series_meta = []
        self.gap_regions = []
        self.build_ui()

    def build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        # -- LEFT SIDEBAR --
        left_panel = QFrame()
        left_panel.setStyleSheet("background-color: #161b22; border: 1px solid #30363d; border-radius: 6px;")
        left_panel.setFixedWidth(300)
        l_layout = QVBoxLayout(left_panel)
        l_layout.setContentsMargins(12, 12, 12, 12)
        l_layout.setSpacing(10)

        btn_load = QPushButton("LOAD RECORDING (.CSV)")
        btn_load.setCursor(Qt.PointingHandCursor)
        btn_load.clicked.connect(self.load_csv)
        btn_load.setStyleSheet("""
            QPushButton {
                background-color: #238636; color: #ffffff; padding: 10px;
                font-weight: bold; border-radius: 5px; border: 1px solid #2ea043;
            }
            QPushButton:hover { background-color: #2ea043; }
        """)
        l_layout.addWidget(btn_load)

        self.lbl_file = QLabel("No file loaded.")
        self.lbl_file.setStyleSheet("color: #94a3b8; font-size: 12px; border: none;")
        self.lbl_file.setWordWrap(True)
        l_layout.addWidget(self.lbl_file)

        mode_lbl = QLabel("VIEW MODE:")
        mode_lbl.setStyleSheet("color: #e6edf3; font-weight: bold; font-size: 12px; border: none;")
        l_layout.addWidget(mode_lbl)

        mode_row = QHBoxLayout()
        self.btn_view_chart = QPushButton("📈 Visuals")
        self.btn_view_stats = QPushButton("📊 Summary")
        for b in (self.btn_view_chart, self.btn_view_stats):
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet("""
                QPushButton {
                    background-color: #21262d; color: #8b949e; border: 1px solid #30363d;
                    padding: 8px; border-radius: 5px; font-weight: bold; font-size: 12px;
                }
                QPushButton:hover { border-color: #58a6ff; color: #e6edf3; }
                QPushButton:checked {
                    background-color: #1f6feb; color: #ffffff; border: 1px solid #58a6ff;
                }
            """)
        self.btn_view_chart.setChecked(True)
        self.btn_view_chart.clicked.connect(lambda: self.switch_view(0))
        self.btn_view_stats.clicked.connect(lambda: self.switch_view(1))
        mode_row.addWidget(self.btn_view_chart)
        mode_row.addWidget(self.btn_view_stats)
        l_layout.addLayout(mode_row)

        sel_hdr_row = QHBoxLayout()
        param_title = QLabel("SELECT PARAMETERS TO PLOT:")
        param_title.setStyleSheet("color: #e6edf3; font-weight: bold; font-size: 12px; border: none;")
        sel_hdr_row.addWidget(param_title)
        sel_hdr_row.addStretch()

        btn_clear_sel = QPushButton("Clear")
        btn_clear_sel.setCursor(Qt.PointingHandCursor)
        btn_clear_sel.clicked.connect(self._clear_selection)
        btn_clear_sel.setStyleSheet("""
            QPushButton {
                background-color: #21262d; color: #c9d1d9; border: 1px solid #30363d;
                padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;
            }
            QPushButton:hover { border-color: #58a6ff; color: #ffffff; }
        """)
        sel_hdr_row.addWidget(btn_clear_sel)
        l_layout.addLayout(sel_hdr_row)

        self.param_list = QListWidget()
        self.param_list.setSelectionMode(QListWidget.MultiSelection)
        self.param_list.itemSelectionChanged.connect(self.plot_data)
        self.param_list.setStyleSheet("""
            QListWidget {
                background-color: #0d1117; border: 1px solid #30363d;
                color: #c9d1d9; padding: 4px; border-radius: 5px;
            }
            QListWidget::item {
                padding: 3px 6px; border-radius: 3px;
            }
            QListWidget::item:selected {
                background-color: #1f6feb; color: #ffffff; font-weight: bold;
            }
        """)
        l_layout.addWidget(self.param_list, stretch=1)

        self.stats_card = QFrame()
        self.stats_card.setStyleSheet(
            "background-color: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 8px;"
        )
        sc_layout = QVBoxLayout(self.stats_card)
        self.lbl_stats = QLabel("SINGLE PARAMETER STATS:\nSelect 1 parameter to inspect\nMin / Max / Average")
        self.lbl_stats.setStyleSheet("font-size: 13px; color: #38bdf8; font-weight: bold; border: none;")
        self.lbl_stats.setWordWrap(True)
        sc_layout.addWidget(self.lbl_stats)
        l_layout.addWidget(self.stats_card)

        # -- RIGHT STACKED AREA --
        self.right_stack = QStackedWidget()

        # Page 0: Interactive MATLAB-Style Big Graph + Controls + Crosshair Readout
        chart_page = QWidget()
        cp_layout = QVBoxLayout(chart_page)
        cp_layout.setContentsMargins(0, 0, 0, 0)
        cp_layout.setSpacing(6)

        chart_ctrl_bar = QFrame()
        chart_ctrl_bar.setStyleSheet(
            "background-color: #161b22; border: 1px solid #30363d; border-radius: 6px;"
        )
        cc_layout = QHBoxLayout(chart_ctrl_bar)
        cc_layout.setContentsMargins(10, 6, 10, 6)
        cc_layout.setSpacing(10)

        scale_lbl = QLabel("Y-AXIS SCALE:")
        scale_lbl.setStyleSheet("color: #e6edf3; font-weight: bold; font-size: 12px; border: none;")
        cc_layout.addWidget(scale_lbl)

        self.btn_scale_raw = QPushButton("Raw True Values")
        self.btn_scale_norm = QPushButton("Normalized (0–100%)")
        for sb in (self.btn_scale_raw, self.btn_scale_norm):
            sb.setCheckable(True)
            sb.setCursor(Qt.PointingHandCursor)
            sb.setStyleSheet("""
                QPushButton {
                    background-color: #21262d; color: #8b949e; border: 1px solid #30363d;
                    padding: 4px 10px; border-radius: 4px; font-weight: bold; font-size: 11px;
                }
                QPushButton:hover { border-color: #58a6ff; color: #e6edf3; }
                QPushButton:checked {
                    background-color: #1f6feb; color: #ffffff; border: 1px solid #58a6ff;
                }
            """)
        self.btn_scale_raw.setChecked(True)
        self.btn_scale_raw.clicked.connect(lambda: self._set_scale_mode(False))
        self.btn_scale_norm.clicked.connect(lambda: self._set_scale_mode(True))
        cc_layout.addWidget(self.btn_scale_raw)
        cc_layout.addWidget(self.btn_scale_norm)

        checkbox_style = """
            QCheckBox {
                color: #c9d1d9; font-size: 12px; font-weight: bold;
                spacing: 6px; border: none; background: transparent;
            }
            QCheckBox::indicator {
                width: 15px; height: 15px; border-radius: 3px;
                border: 1px solid #484f58; background-color: #0d1117;
            }
            QCheckBox::indicator:hover {
                border-color: #58a6ff;
            }
            QCheckBox::indicator:checked {
                background-color: #1f6feb; border: 1px solid #79c0ff;
            }
        """

        self.chk_keepalive = QCheckBox("Keepalive (Trigger=0)")
        self.chk_keepalive.setChecked(True)
        self.chk_keepalive.setCursor(Qt.PointingHandCursor)
        self.chk_keepalive.setStyleSheet(checkbox_style)
        self.chk_keepalive.stateChanged.connect(self._on_filter_changed)
        cc_layout.addWidget(self.chk_keepalive)

        self.chk_markers = QCheckBox("Data Markers")
        self.chk_markers.setChecked(True)
        self.chk_markers.setCursor(Qt.PointingHandCursor)
        self.chk_markers.setStyleSheet(checkbox_style)
        self.chk_markers.stateChanged.connect(self.plot_data)
        cc_layout.addWidget(self.chk_markers)

        cc_layout.addStretch()

        btn_reset_zoom = QPushButton("Reset Zoom")
        btn_reset_zoom.setCursor(Qt.PointingHandCursor)
        btn_reset_zoom.clicked.connect(self._reset_zoom)
        btn_reset_zoom.setStyleSheet("""
            QPushButton {
                background-color: #21262d; color: #c9d1d9; border: 1px solid #30363d;
                padding: 4px 10px; border-radius: 4px; font-weight: bold; font-size: 11px;
            }
            QPushButton:hover { border-color: #58a6ff; color: #ffffff; }
        """)
        cc_layout.addWidget(btn_reset_zoom)
        cp_layout.addWidget(chart_ctrl_bar)

        self.lbl_hover = QLabel("Move '+' crosshair over the graph to inspect X/Y axis projections & exact unrounded values.")
        self.lbl_hover.setStyleSheet(
            "background-color: #161b22; color: #cbd5e1; border: 1px solid #30363d; "
            "border-radius: 4px; padding: 6px 10px; font-size: 12px; font-weight: bold;"
        )
        self.lbl_hover.setWordWrap(True)
        cp_layout.addWidget(self.lbl_hover)

        self.plot_widget = pg.PlotWidget(title="Historical Flight Data Inspector (Scroll to Zoom, Drag to Pan)")
        apply_matlab_plot_style(self.plot_widget)
        self.plot_widget.setLabel("bottom", "Elapsed Flight Time (s)")
        self.plot_widget.setLabel("left", "True Parameter Value")
        add_matlab_legend(self.plot_widget, offset=(12, 12))

        self.crosshair = MatlabCrosshairOverlay(self.plot_widget)
        self.proxy = pg.SignalProxy(self.plot_widget.scene().sigMouseMoved, rateLimit=60, slot=self._on_mouse_moved)
        cp_layout.addWidget(self.plot_widget, stretch=1)

        self.right_stack.addWidget(chart_page)

        # Page 1: Independent Per-Parameter Statistics Table
        stats_page = QWidget()
        sp_layout = QVBoxLayout(stats_page)
        sp_layout.setContentsMargins(0, 0, 0, 0)

        sp_header = QLabel("📊 INDEPENDENT PARAMETER SUMMARY (Calculated Separately per Parameter)")
        sp_header.setStyleSheet("color: #e6edf3; font-size: 14px; font-weight: bold; padding: 6px;")
        sp_layout.addWidget(sp_header)

        self.stats_table = QTableWidget()
        self.stats_table.setColumnCount(5)
        self.stats_table.setHorizontalHeaderLabels(["Parameter", "Valid Samples", "Minimum", "Maximum", "Average"])
        self.stats_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, 5):
            self.stats_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.stats_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.stats_table.setAlternatingRowColors(True)
        self.stats_table.setStyleSheet("""
            QTableWidget {
                background-color: #0d1117; alternate-background-color: #161b22;
                color: #e6edf3; border: 1px solid #30363d; font-size: 13px;
            }
            QHeaderView::section {
                background-color: #161b22; color: #38bdf8; font-weight: bold;
                padding: 8px; border: 1px solid #30363d;
            }
        """)
        sp_layout.addWidget(self.stats_table)
        self.right_stack.addWidget(stats_page)

        layout.addWidget(left_panel)
        layout.addWidget(self.right_stack, stretch=1)

    def switch_view(self, index):
        self.right_stack.setCurrentIndex(index)
        self.btn_view_chart.setChecked(index == 0)
        self.btn_view_stats.setChecked(index == 1)

    def _set_scale_mode(self, normalized: bool):
        self.btn_scale_raw.setChecked(not normalized)
        self.btn_scale_norm.setChecked(normalized)
        self.plot_data()

    def _clear_selection(self):
        self.param_list.clearSelection()

    def _reset_zoom(self):
        self.plot_widget.enableAutoRange(axis="xy", enable=True)
        self.plot_widget.autoRange()

    def _on_filter_changed(self):
        if self.loaded_data:
            self._populate_all_stats_table(list(self.loaded_data.keys()))
            self.plot_data()

    def _format_value(self, col_name: str, val) -> str:
        if val is None or (isinstance(val, float) and math.isnan(val)):
            return "GAP / N/A"
        if self.is_integer_col.get(col_name, False):
            return str(int(round(val)))
        return f"{val}"

    @staticmethod
    def _parse_numeric(col_name: str, raw_val: str):
        if col_name in TEXT_SERIAL_COLUMNS or raw_val is None:
            return None, False
        txt = str(raw_val).strip()
        if txt == "":
            return None, False
        low = txt.lower()
        if low == "true":
            return 1.0, True
        if low == "false":
            return 0.0, True
        try:
            num = float(txt)
            is_int = ("." not in txt and "e" not in low)
            return num, is_int
        except (ValueError, TypeError):
            return None, False

    def _compute_time_axis(self):
        total_rows = len(self.timestamps)
        self.elapsed_seconds = []
        self.use_elapsed_x = False
        if total_rows == 0:
            self.use_elapsed_x = True
            return

        raw_epochs = []
        fwd_col = self.loaded_data.get("Forwarder_Timestamp")
        for idx in range(total_rows):
            ep = None
            if fwd_col is not None and idx < len(fwd_col) and fwd_col[idx] is not None and fwd_col[idx] > 0.0:
                ep = fwd_col[idx]
            else:
                ts_str = self.timestamps[idx].strip()
                if ts_str:
                    try:
                        ep = datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()
                    except ValueError:
                        ep = None
            raw_epochs.append(ep)

        valid_epochs = [e for e in raw_epochs if e is not None]
        if len(valid_epochs) >= 2:
            t0 = valid_epochs[0]
            span = max(valid_epochs) - min(valid_epochs)
            if span > 0.0:
                last_t = 0.0
                for ep in raw_epochs:
                    if ep is not None:
                        last_t = max(last_t, ep - t0)
                    self.elapsed_seconds.append(last_t)
                self.use_elapsed_x = True
                return

        self.elapsed_seconds = [float(i) for i in range(total_rows)]

    def _build_gap_index(self):
        """
        Precomputes O(1) prefix-sum arrays over the raw unfiltered CSV rows so hiding
        keepalive rows (Trigger=0) never creates false packet-dropout gap alerts, while
        catching packet drops, sequence resets (forwarder restarts), and link timeouts.
        """
        total_rows = len(self.timestamps)
        self.cumulative_link_gaps = [0] * total_rows
        self.cumulative_e1_offline = [0] * total_rows
        self.cumulative_e2_offline = [0] * total_rows
        if total_rows == 0:
            return

        seq_series = self.loaded_data.get("Packet_Seq")
        seq_gap_series = self.loaded_data.get("Seq_Gap")
        fwd_ts_series = self.loaded_data.get("Forwarder_Timestamp")
        conn1_series = self.loaded_data.get("ESC1_Connected")
        conn2_series = self.loaded_data.get("ESC2_Connected")

        if conn1_series and conn1_series[0] is not None and conn1_series[0] == 0.0:
            self.cumulative_e1_offline[0] = 1
        if conn2_series and conn2_series[0] is not None and conn2_series[0] == 0.0:
            self.cumulative_e2_offline[0] = 1

        for k in range(1, total_rows):
            link_gap = False
            if seq_series and k < len(seq_series):
                s_prev = seq_series[k - 1]
                s_curr = seq_series[k]
                if s_prev is not None and s_curr is not None:
                    sp = int(round(s_prev))
                    sc = int(round(s_curr))
                    if sp > 0 and sc > 0:
                        if sc - sp > 1 or sc < sp:
                            link_gap = True
                        elif sc == 1 and sp == 1:
                            if (
                                fwd_ts_series
                                and k < len(fwd_ts_series)
                                and fwd_ts_series[k] is not None
                                and fwd_ts_series[k - 1] is not None
                                and fwd_ts_series[k] != fwd_ts_series[k - 1]
                            ):
                                link_gap = True

            if not link_gap and seq_gap_series and k < len(seq_gap_series):
                sg = seq_gap_series[k]
                if sg is not None and int(round(sg)) != 0:
                    link_gap = True

            if not link_gap and self.use_elapsed_x and k < len(self.elapsed_seconds):
                if (self.elapsed_seconds[k] - self.elapsed_seconds[k - 1]) > DROPOUT_GAP_THRESHOLD_S:
                    link_gap = True

            self.cumulative_link_gaps[k] = self.cumulative_link_gaps[k - 1] + (1 if link_gap else 0)

            e1_off = 1 if (conn1_series and k < len(conn1_series) and conn1_series[k] is not None and conn1_series[k] == 0.0) else 0
            e2_off = 1 if (conn2_series and k < len(conn2_series) and conn2_series[k] is not None and conn2_series[k] == 0.0) else 0
            self.cumulative_e1_offline[k] = self.cumulative_e1_offline[k - 1] + e1_off
            self.cumulative_e2_offline[k] = self.cumulative_e2_offline[k - 1] + e2_off

    def _audit_packet_integrity(self) -> str:
        seq_series = self.loaded_data.get("Packet_Seq")
        if not seq_series:
            return ""
        fwd_ts_series = self.loaded_data.get("Forwarder_Timestamp")
        valid_entries = [
            (idx, int(round(s)))
            for idx, s in enumerate(seq_series)
            if s is not None and int(round(s)) > 0
        ]
        if len(valid_entries) < 2:
            return ""
        dropped = 0
        gap_events = 0
        resets = 0
        for i in range(1, len(valid_entries)):
            prev_idx, sp = valid_entries[i - 1]
            curr_idx, sc = valid_entries[i]
            gap = sc - sp
            if gap > 1:
                dropped += (gap - 1)
                gap_events += 1
            elif gap < 0:
                resets += 1
                gap_events += 1
                if sc > 1:
                    dropped += (sc - 1)
            elif sc == 1 and sp == 1:
                if (
                    fwd_ts_series
                    and curr_idx < len(fwd_ts_series)
                    and fwd_ts_series[curr_idx] is not None
                    and fwd_ts_series[prev_idx] is not None
                    and fwd_ts_series[curr_idx] != fwd_ts_series[prev_idx]
                ):
                    resets += 1
                    gap_events += 1
        if gap_events == 0:
            return "\nLink Integrity: 100% (0 Dropped)"
        if resets > 0:
            return f"\nLink Gaps: {gap_events} ({dropped} lost, {resets} reset)"
        return f"\nLink Gaps: {gap_events} ({dropped} pkts lost)"

    def _get_filtered_row_indices(self):
        total_rows = len(self.timestamps)
        if self.chk_keepalive.isChecked() or "Trigger_ESC" not in self.loaded_data:
            return list(range(total_rows))
        trig_series = self.loaded_data["Trigger_ESC"]
        return [
            idx for idx in range(total_rows)
            if idx < len(trig_series) and trig_series[idx] is not None and int(round(trig_series[idx])) != 0
        ]

    def _is_row_gap_from_prev(self, prev_r_idx: int, curr_r_idx: int) -> bool:
        if curr_r_idx <= prev_r_idx or prev_r_idx < 0:
            return False
        if curr_r_idx < len(self.cumulative_link_gaps):
            return (self.cumulative_link_gaps[curr_r_idx] - self.cumulative_link_gaps[prev_r_idx]) > 0
        return False

    def _had_esc_offline_between(self, esc_prefix: str, prev_r_idx: int, curr_r_idx: int) -> bool:
        if curr_r_idx <= prev_r_idx or prev_r_idx < 0:
            return False
        if esc_prefix == "ESC1_" and curr_r_idx < len(self.cumulative_e1_offline):
            return (self.cumulative_e1_offline[curr_r_idx] - self.cumulative_e1_offline[prev_r_idx]) > 0
        if esc_prefix == "ESC2_" and curr_r_idx < len(self.cumulative_e2_offline):
            return (self.cumulative_e2_offline[curr_r_idx] - self.cumulative_e2_offline[prev_r_idx]) > 0
        return False

    def load_csv(self):
        dialog = QFileDialog(self, "Open Flight Data", str(LOG_DIR), "CSV Files (*.csv)")
        dialog.setFileMode(QFileDialog.ExistingFile)
        dialog.setStyleSheet("""
            QFileDialog {
                background-color: #0d1117;
                color: #e6edf3;
            }
            QLabel {
                color: #e6edf3;
                background-color: transparent;
                font-size: 12px;
            }
            QLineEdit, QComboBox {
                background-color: #161b22;
                color: #e6edf3;
                border: 1px solid #30363d;
                border-radius: 4px;
                padding: 4px 8px;
            }
            QComboBox QAbstractItemView {
                background-color: #161b22;
                color: #e6edf3;
                selection-background-color: #1f6feb;
                selection-color: #ffffff;
            }
            QTreeView, QListView {
                background-color: #0d1117;
                alternate-background-color: #161b22;
                color: #e6edf3;
                border: 1px solid #30363d;
                selection-background-color: #1f6feb;
                selection-color: #ffffff;
            }
            QHeaderView::section {
                background-color: #161b22;
                color: #38bdf8;
                font-weight: bold;
                padding: 5px;
                border: 1px solid #30363d;
            }
            QPushButton {
                background-color: #21262d;
                color: #e6edf3;
                border: 1px solid #30363d;
                border-radius: 5px;
                padding: 6px 14px;
                font-weight: bold;
            }
            QPushButton:hover {
                border-color: #58a6ff;
                background-color: #30363d;
            }
            QToolButton {
                background-color: #21262d;
                color: #e6edf3;
                border: 1px solid #30363d;
                border-radius: 4px;
                padding: 4px;
            }
            QToolButton:hover {
                border-color: #58a6ff;
            }
        """)

        if dialog.exec_() != QFileDialog.Accepted:
            return
        selected_files = dialog.selectedFiles()
        if not selected_files:
            return
        path = selected_files[0]

        self.lbl_file.setText(f"Loaded: {os.path.basename(path)}")
        self.loaded_data.clear()
        self.is_integer_col.clear()
        self.raw_text_data.clear()
        self.timestamps.clear()
        self.elapsed_seconds.clear()
        self.cumulative_link_gaps.clear()
        self.cumulative_e1_offline.clear()
        self.cumulative_e2_offline.clear()
        self.param_list.clear()
        self.plot_widget.clear()
        add_matlab_legend(self.plot_widget, offset=(12, 12))
        self.crosshair.attach()
        self.stats_table.setRowCount(0)

        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                headers = [h.strip() for h in (reader.fieldnames or []) if h and h.strip()]
                if len(headers) < 2:
                    self.lbl_file.setText("Error: Invalid or empty CSV file.")
                    return

                param_headers = headers[1:]
                for h in param_headers:
                    self.loaded_data[h] = []
                    self.raw_text_data[h] = []
                    self.is_integer_col[h] = True

                for row in reader:
                    ts_val = (row.get(headers[0]) or "").strip()
                    if not ts_val and all((row.get(h) or "").strip() == "" for h in param_headers):
                        continue
                    self.timestamps.append(ts_val)
                    for h in param_headers:
                        raw_str = row.get(h, "")
                        self.raw_text_data[h].append(raw_str)
                        num, is_int = self._parse_numeric(h, raw_str)
                        self.loaded_data[h].append(num)
                        if num is not None and not is_int:
                            self.is_integer_col[h] = False

                self._compute_time_axis()
                self._build_gap_index()

                for h in param_headers:
                    if h not in NON_Y_AXIS_COLUMNS:
                        self.param_list.addItem(h)

                self._populate_all_stats_table(param_headers)

                self.param_list.blockSignals(True)
                default_targets = {"ESC1_RPM", "ESC2_RPM"}
                matched_any = False
                for idx in range(self.param_list.count()):
                    item = self.param_list.item(idx)
                    if item.text() in default_targets:
                        item.setSelected(True)
                        matched_any = True
                if not matched_any and self.param_list.count() > 0:
                    self.param_list.item(0).setSelected(True)
                self.param_list.blockSignals(False)
                self.plot_data()

                duration_txt = (
                    f"\nDuration: {self.elapsed_seconds[-1]:.2f} s"
                    if self.use_elapsed_x and self.elapsed_seconds
                    else ""
                )
                integrity_txt = self._audit_packet_integrity()
                self.lbl_file.setText(
                    f"Loaded: {os.path.basename(path)}\n"
                    f"Total Rows: {len(self.timestamps)}"
                    f"{duration_txt}{integrity_txt}"
                )
        except Exception as e:
            self.lbl_file.setText(f"Error loading CSV: {e}")

    def _populate_all_stats_table(self, param_headers):
        row_indices = self._get_filtered_row_indices()
        self.stats_table.setRowCount(len(param_headers))
        for row_idx, param in enumerate(param_headers):
            self.stats_table.setItem(row_idx, 0, QTableWidgetItem(param))

            if param in TEXT_SERIAL_COLUMNS:
                serials = sorted({
                    self.raw_text_data[param][i].strip()
                    for i in row_indices
                    if i < len(self.raw_text_data[param]) and self.raw_text_data[param][i].strip()
                })
                self.stats_table.setItem(row_idx, 1, QTableWidgetItem(str(len(row_indices))))
                serial_label = ", ".join(serials) if serials else "N/A"
                self.stats_table.setItem(row_idx, 2, QTableWidgetItem(serial_label))
                self.stats_table.setItem(row_idx, 3, QTableWidgetItem(serial_label))
                self.stats_table.setItem(row_idx, 4, QTableWidgetItem("ID (Hex)"))
                continue

            series = self.loaded_data[param]
            valid_vals = [series[i] for i in row_indices if i < len(series) and series[i] is not None]
            count = len(valid_vals)
            self.stats_table.setItem(row_idx, 1, QTableWidgetItem(str(count)))

            if count > 0:
                p_min = min(valid_vals)
                p_max = max(valid_vals)
                p_avg = sum(valid_vals) / count
                self.stats_table.setItem(row_idx, 2, QTableWidgetItem(self._format_value(param, p_min)))
                self.stats_table.setItem(row_idx, 3, QTableWidgetItem(self._format_value(param, p_max)))
                self.stats_table.setItem(row_idx, 4, QTableWidgetItem(f"{p_avg}"))
            else:
                for col in range(2, 5):
                    self.stats_table.setItem(row_idx, col, QTableWidgetItem("N/A"))

    def plot_data(self):
        self.plot_widget.clear()
        add_matlab_legend(self.plot_widget, offset=(12, 12))
        self.crosshair.attach()

        self.plotted_series_meta.clear()
        self.active_x_axis.clear()
        self.active_row_indices.clear()
        self.gap_regions.clear()

        selected = [item.text() for item in self.param_list.selectedItems()]
        normalized = self.btn_scale_norm.isChecked()
        show_markers = self.chk_markers.isChecked()

        if self.use_elapsed_x:
            self.plot_widget.setLabel("bottom", "Elapsed Flight Time (s)")
        else:
            self.plot_widget.setLabel("bottom", "Sample Index")

        if normalized:
            self.plot_widget.setLabel("left", "Normalized Scale (%)")
        elif len(selected) == 1 and selected[0] in COLUMN_UNITS:
            self.plot_widget.setLabel("left", COLUMN_UNITS[selected[0]])
        else:
            self.plot_widget.setLabel("left", "True Parameter Value")

        if not selected:
            self.lbl_stats.setText("SINGLE PARAMETER STATS:\nSelect 1 parameter to inspect\nMin / Max / Average")
            self.lbl_hover.setText("Select one or more parameters on the left to plot.")
            return

        row_indices = self._get_filtered_row_indices()
        self.active_row_indices = row_indices
        self.active_x_axis = [self.elapsed_seconds[i] for i in row_indices if i < len(self.elapsed_seconds)]

        for pos in range(1, len(row_indices)):
            prev_r = row_indices[pos - 1]
            curr_r = row_indices[pos]
            if self._is_row_gap_from_prev(prev_r, curr_r):
                x0 = self.elapsed_seconds[prev_r]
                x1 = self.elapsed_seconds[curr_r]
                if x1 > x0:
                    region = pg.LinearRegionItem(
                        values=(x0, x1),
                        movable=False,
                        brush=pg.mkBrush(248, 81, 73, 28),
                        pen=pg.mkPen(248, 81, 73, 90, width=1, style=Qt.DotLine),
                    )
                    region.setAcceptedMouseButtons(Qt.NoButton)
                    region.setAcceptHoverEvents(False)
                    region.setZValue(-10)
                    self.plot_widget.addItem(region, ignoreBounds=True)
                    self.gap_regions.append(region)

        conn1_series = self.loaded_data.get("ESC1_Connected")
        conn2_series = self.loaded_data.get("ESC2_Connected")

        for i, param in enumerate(selected):
            raw_series = self.loaded_data.get(param, [])
            x_data = []
            y_raw = []
            valid_row_order = []
            prev_valid_r = None
            esc_prefix = "ESC1_" if (param.startswith("ESC1_") and param != "ESC1_Connected") else (
                "ESC2_" if (param.startswith("ESC2_") and param != "ESC2_Connected") else ""
            )

            for r_idx in row_indices:
                if r_idx >= len(raw_series) or raw_series[r_idx] is None:
                    continue

                esc_offline = False
                if esc_prefix == "ESC1_" and conn1_series:
                    if r_idx < len(conn1_series) and conn1_series[r_idx] is not None and conn1_series[r_idx] == 0.0:
                        esc_offline = True
                elif esc_prefix == "ESC2_" and conn2_series:
                    if r_idx < len(conn2_series) and conn2_series[r_idx] is not None and conn2_series[r_idx] == 0.0:
                        esc_offline = True

                intervening_offline = (
                    prev_valid_r is not None
                    and esc_prefix != ""
                    and self._had_esc_offline_between(esc_prefix, prev_valid_r, r_idx)
                )

                if prev_valid_r is not None and (
                    esc_offline
                    or intervening_offline
                    or self._is_row_gap_from_prev(prev_valid_r, r_idx)
                ):
                    x_data.append(self.elapsed_seconds[r_idx])
                    y_raw.append(float("nan"))

                if not esc_offline:
                    x_data.append(self.elapsed_seconds[r_idx])
                    y_raw.append(raw_series[r_idx])
                    valid_row_order.append(r_idx)
                    prev_valid_r = r_idx

            finite_vals = [v for v in y_raw if not math.isnan(v)]
            if not finite_vals:
                continue

            if normalized:
                p_min = min(finite_vals)
                p_max = max(finite_vals)
                span = p_max - p_min
                y_plot = []
                for v in y_raw:
                    if math.isnan(v):
                        y_plot.append(float("nan"))
                    elif span > 0.0:
                        y_plot.append(((v - p_min) / span) * 100.0)
                    else:
                        y_plot.append(50.0 if p_max != 0.0 else 0.0)
            else:
                y_plot = y_raw

            row_to_plot_y = {}
            finite_plot_vals = [v for v in y_plot if not math.isnan(v)]
            for r_key, py_val in zip(valid_row_order, finite_plot_vals):
                row_to_plot_y[r_key] = py_val

            color = MATLAB_COLORS[i % len(MATLAB_COLORS)]
            pen = pg.mkPen(color=color, width=2.0)
            plot_kwargs = {
                "name": param,
                "pen": pen,
                "connect": "finite",
                "clipToView": True,
            }
            if show_markers and len(finite_vals) <= 5000:
                plot_kwargs["symbol"] = "o"
                plot_kwargs["symbolSize"] = 4
                plot_kwargs["symbolPen"] = color
                plot_kwargs["symbolBrush"] = color

            self.plot_widget.plot(x_data, y_plot, **plot_kwargs)
            self.plotted_series_meta.append((param, color, raw_series, row_to_plot_y))

        self.plot_widget.enableAutoRange(axis="xy", enable=True)
        self.plot_widget.autoRange()

        if len(selected) == 1:
            param = selected[0]
            valid_vals = [
                self.loaded_data[param][i]
                for i in row_indices
                if i < len(self.loaded_data[param]) and self.loaded_data[param][i] is not None
            ]
            if valid_vals:
                p_min = min(valid_vals)
                p_max = max(valid_vals)
                p_avg = sum(valid_vals) / len(valid_vals)
                self.lbl_stats.setText(
                    f"STATS ({param}):\n"
                    f"Samples: {len(valid_vals)}\n"
                    f"Min: {self._format_value(param, p_min)}\n"
                    f"Max: {self._format_value(param, p_max)}\n"
                    f"Avg: {p_avg}"
                )
            else:
                self.lbl_stats.setText(f"STATS ({param}):\nNo valid samples")
        else:
            scale_tip = (
                "Normalized mode active (0–100%).\n"
                if normalized
                else "Tip: Different units? Click\n'Normalized (0–100%)' above.\n"
            )
            self.lbl_stats.setText(
                f"{len(selected)} parameters plotted.\n"
                f"{scale_tip}"
                "Click 'Summary' above to\n"
                "view independent stats for each."
            )

    def _on_mouse_moved(self, evt):
        if self.right_stack.currentIndex() != 0:
            return
        pos = evt[0]
        if not self.plot_widget.sceneBoundingRect().contains(pos):
            self.crosshair.hide()
            return

        mouse_point = self.plot_widget.plotItem.vb.mapSceneToView(pos)
        cursor_x = mouse_point.x()
        cursor_y = mouse_point.y()

        selected = [item.text() for item in self.param_list.selectedItems()]
        if self.btn_scale_norm.isChecked():
            y_unit_suffix = " %"
        elif len(selected) == 1 and selected[0] in COLUMN_UNITS:
            y_unit_suffix = f" {COLUMN_UNITS[selected[0]]}"
        else:
            y_unit_suffix = ""

        if self.use_elapsed_x or not self.active_x_axis:
            x_badge_txt = f"{cursor_x:.2f} s"
        else:
            x_badge_txt = f"{cursor_x:.2f}" if abs(cursor_x - round(cursor_x)) > 1e-3 else f"{int(round(cursor_x))}"
        y_badge_txt = f"{cursor_y:.4g}{y_unit_suffix}"

        if not self.active_x_axis or not self.plotted_series_meta:
            self.crosshair.update(
                cursor_x=cursor_x,
                cursor_y=cursor_y,
                x_label_txt=x_badge_txt,
                y_label_txt=y_badge_txt,
                curve_points=[],
            )
            return

        pos_idx = bisect_left(self.active_x_axis, cursor_x)
        if pos_idx <= 0:
            nearest_pos = 0
        elif pos_idx >= len(self.active_x_axis):
            nearest_pos = len(self.active_x_axis) - 1
        else:
            before = self.active_x_axis[pos_idx - 1]
            after = self.active_x_axis[pos_idx]
            nearest_pos = pos_idx if abs(after - cursor_x) < abs(cursor_x - before) else pos_idx - 1

        # Evaluate the true bracketing interval (pos_idx - 1, pos_idx) around cursor_x so BOTH
        # the left half and right half of any shaded red dropout zone report the gap accurately
        in_gap = False
        gap_x0 = 0.0
        gap_x1 = 0.0
        if 0 < pos_idx < len(self.active_x_axis):
            left_r = self.active_row_indices[pos_idx - 1]
            right_r = self.active_row_indices[pos_idx]
            if self._is_row_gap_from_prev(left_r, right_r):
                x0 = self.elapsed_seconds[left_r]
                x1 = self.elapsed_seconds[right_r]
                span = x1 - x0
                edge_margin = min(0.05, span * 0.15)
                if span > 0.0 and (x0 + edge_margin) < cursor_x < (x1 - edge_margin):
                    in_gap = True
                    gap_x0 = x0
                    gap_x1 = x1

        snapped_x = self.active_x_axis[nearest_pos]
        row_idx = self.active_row_indices[nearest_pos]

        curve_pts = []
        if not in_gap:
            for _param, color, _series, row_to_plot_y in self.plotted_series_meta:
                if row_idx in row_to_plot_y:
                    curve_pts.append((snapped_x, row_to_plot_y[row_idx], color))

        self.crosshair.update(
            cursor_x=cursor_x,
            cursor_y=cursor_y,
            x_label_txt=x_badge_txt,
            y_label_txt=y_badge_txt,
            curve_points=curve_pts,
        )

        if in_gap:
            self.lbl_hover.setText(
                f"<span style='color:#f85149;'>⚠ DATA DROPOUT / GAP ({gap_x0:.3f}s → {gap_x1:.3f}s, "
                f"Δt = {gap_x1 - gap_x0:.3f}s) at X = {cursor_x:.3f}s, Y = {cursor_y:.4g} "
                f"(No packets received in this interval)</span>"
            )
            return

        ts_str = self.timestamps[row_idx] if row_idx < len(self.timestamps) else ""
        time_label = (
            f"Sample X: {snapped_x:.3f}s | Cursor Y: {cursor_y:.4g}"
            if self.use_elapsed_x
            else f"Row: {int(snapped_x)} | Y: {cursor_y:.4g}"
        )

        readings = []
        for param, color, series, _ in self.plotted_series_meta[:8]:
            val = series[row_idx] if row_idx < len(series) else None
            val_txt = self._format_value(param, val)
            readings.append(f"<span style='color:{color};'>{param}: {val_txt}</span>")

        extra_cnt = len(self.plotted_series_meta) - 8
        suffix = f" | +{extra_cnt} more" if extra_cnt > 0 else ""
        self.lbl_hover.setText(
            f"{time_label} ({ts_str})  |  " + "  |  ".join(readings) + suffix
        )


# ==========================================
# 3. MAIN WINDOW CONTROLLER
# ==========================================
class EscAnalyzerApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ESC Telemetry Studio — Real-Time Telemetry & Data Science Suite Provided by MNM (Murodov Narimonjon Muxtorovich)")
        self.resize(1180, 820)
        self.setMinimumSize(820, 580)
        self.setStyleSheet("QMainWindow, QWidget { background-color: #0d1117; font-family: 'Segoe UI', Arial; }")

        self.record_queue = queue.Queue(maxsize=0)
        self.record_lock = QMutex()
        self.is_recording = False
        self.active_session_id = 0
        self.is_datalink_online = False

        self._build_ui()
        self._start_services()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # -- TOP BAR (Network & Datalink-Gated Recording Controls) --
        top_bar = QFrame()
        top_bar.setStyleSheet("background-color: #161b22; border: 1px solid #30363d; border-radius: 6px;")
        tb_layout = QHBoxLayout(top_bar)
        tb_layout.setContentsMargins(14, 10, 14, 10)

        self.lbl_net_status = QLabel("● DATALINK OFFLINE (Port 5056)")
        self.lbl_net_status.setStyleSheet("color: #f85149; font-weight: bold; font-size: 14px; border: none;")

        self.lbl_rec_status = QLabel("● NOT RECORDING")
        self.lbl_rec_status.setStyleSheet("color: #8b949e; font-weight: bold; font-size: 14px; border: none;")

        self.btn_start = QPushButton("▶ START RECORDING")
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.setToolTip("Requires active datalink to start a new CSV recording.")
        self.btn_start.setStyleSheet("""
            QPushButton { background-color: #238636; color: white; padding: 10px 18px; font-weight: bold; border-radius: 5px; }
            QPushButton:hover:!disabled { background-color: #2ea043; }
            QPushButton:disabled { background-color: #21262d; color: #484f58; border: 1px solid #30363d; }
        """)
        self.btn_start.setEnabled(False)

        self.btn_stop = QPushButton("⏹ STOP RECORDING")
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setToolTip("Manually stop and finalize the current CSV recording.")
        self.btn_stop.setStyleSheet("""
            QPushButton { background-color: #da3633; color: white; padding: 10px 18px; font-weight: bold; border-radius: 5px; }
            QPushButton:hover:!disabled { background-color: #f85149; }
            QPushButton:disabled { background-color: #21262d; color: #484f58; border: 1px solid #30363d; }
        """)
        self.btn_stop.setEnabled(False)

        self.btn_start.clicked.connect(self.cmd_start_rec)
        self.btn_stop.clicked.connect(self.cmd_stop_rec)

        tb_layout.addWidget(self.lbl_net_status)
        tb_layout.addStretch()
        tb_layout.addWidget(self.lbl_rec_status)
        tb_layout.addSpacing(14)
        tb_layout.addWidget(self.btn_start)
        tb_layout.addWidget(self.btn_stop)

        layout.addWidget(top_bar)

        # -- TABS --
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("""
            QTabBar::tab { min-width: 220px; background: #161b22; border: 1px solid #30363d; padding: 10px 26px; color: #8b949e; font-weight: bold; }
            QTabBar::tab:selected { background: #1f6feb; color: white; }
            QTabWidget::pane { border: 1px solid #30363d; border-radius: 4px; }
        """)

        self.tab_live = LiveDashboardTab(self)
        self.tab_analytics = AnalyticsTab()

        self.tabs.addTab(self.tab_live, "📡 LIVE DATA DASHBOARD ")
        self.tabs.addTab(self.tab_analytics, " 📜 HISTORICAL DATA SCIENCE ")

        layout.addWidget(self.tabs)

    def _start_services(self):
        self.rcv_thread = EscReceiverThread(self.record_queue)
        self.rcv_thread.data_received.connect(self.tab_live.update_ui)
        self.rcv_thread.link_status.connect(self.on_net_status)
        self.rcv_thread.packet_corrupted.connect(self.tab_live.on_corrupted_packet)
        self.rcv_thread.start()

        self.csv_thread = CsvRecordingManager(self.record_queue)
        self.csv_thread.status_updated.connect(self.on_rec_status)
        self.csv_thread.start()

    def cmd_start_rec(self):
        with QMutexLocker(self.record_lock):
            if self.is_recording or not self.is_datalink_online:
                return
            self.is_recording = True
            self.active_session_id += 1
            sid = self.active_session_id

        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(False)
        self.lbl_rec_status.setText("● INITIALIZING CSV...")
        self.record_queue.put_nowait(("START", sid))

    def cmd_stop_rec(self):
        with QMutexLocker(self.record_lock):
            if not self.is_recording:
                return
            self.is_recording = False
            self.active_session_id += 1

        self.btn_stop.setEnabled(False)
        self.btn_start.setEnabled(False)
        self.lbl_rec_status.setText("● FINALIZING FILE...")
        self.record_queue.put_nowait(("STOP", None))

    @pyqtSlot(bool)
    def on_net_status(self, is_online):
        self.is_datalink_online = is_online
        if is_online:
            self.lbl_net_status.setText("● DATALINK ONLINE (Port 5056)")
            self.lbl_net_status.setStyleSheet("color: #3fb950; font-weight: bold; font-size: 14px; border: none;")
        else:
            self.lbl_net_status.setText("● DATALINK TIMEOUT (Waiting for packets...)")
            self.lbl_net_status.setStyleSheet("color: #f85149; font-weight: bold; font-size: 14px; border: none;")
            self.tab_live.on_link_dropout()

        with QMutexLocker(self.record_lock):
            currently_recording = self.is_recording

        if not currently_recording:
            self.btn_start.setEnabled(is_online)
            self.btn_stop.setEnabled(False)

    @pyqtSlot(int, bool, str, int)
    def on_rec_status(self, session_id, is_recording, filename, count):
        with QMutexLocker(self.record_lock):
            if is_recording and session_id != self.active_session_id:
                return
            self.is_recording = is_recording

        if is_recording:
            self.lbl_rec_status.setText(f"● RECORDING | {filename} | Samples: {count}")
            self.lbl_rec_status.setStyleSheet("color: #f85149; font-weight: bold; font-size: 14px; border: none;")
            self.btn_start.setEnabled(False)
            self.btn_stop.setEnabled(True)
        else:
            if filename.startswith("FILE ERROR"):
                self.lbl_rec_status.setText(f"● {filename}")
                self.lbl_rec_status.setStyleSheet("color: #f85149; font-weight: bold; font-size: 14px; border: none;")
            elif count > 0:
                self.lbl_rec_status.setText(f"● SAVED ({count} samples)")
                self.lbl_rec_status.setStyleSheet("color: #3fb950; font-weight: bold; font-size: 14px; border: none;")
            else:
                self.lbl_rec_status.setText("● NOT RECORDING")
                self.lbl_rec_status.setStyleSheet("color: #8b949e; font-weight: bold; font-size: 14px; border: none;")
            self.btn_start.setEnabled(self.is_datalink_online)
            self.btn_stop.setEnabled(False)

    def closeEvent(self, event):
        self.rcv_thread.stop()
        with QMutexLocker(self.record_lock):
            self.is_recording = False
            self.active_session_id += 1
        self.csv_thread.stop_thread()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = EscAnalyzerApp()
    win.show()
    sys.exit(app.exec_())
