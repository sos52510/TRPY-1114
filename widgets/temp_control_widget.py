# widgets/temp_control_widget.py
from __future__ import annotations
import threading, time
from typing import List
from PyQt5 import QtCore, QtWidgets
from drivers.temp import (
    TempControllerBase, create_temp_controller,
    Cryocon32B, LakeShore335, LakeShore336,
)
from widgets.outmode_setup_dialog import OutmodeSetupDialog

# widgets/temp_control_widget.py

# -------- 自動序列 Worker --------
class TempSeqWorker(QtCore.QThread):
    progressed = QtCore.pyqtSignal(str)      # 狀態字串
    finished_seq = QtCore.pyqtSignal(bool)   # 是否正常完成

    def __init__(self, ctrl: TempControllerBase, setpoints: List[float],
                 tolK: float, dwell_s: int, range_code: int,
                 mode_closed: bool, scan_done_event: threading.Event, request_scan_sig: QtCore.pyqtSignal):
        super().__init__()
        self.ctrl = ctrl
        self.setpoints = list(setpoints)
        self.tol = float(tolK)
        self.dwell = int(dwell_s)
        self.range_code = int(range_code)
        self.mode_closed = bool(mode_closed)
        self._stop = False
        self.scan_done_event = scan_done_event
        self.request_scan_sig = request_scan_sig

    def stop(self):
        self._stop = True

    def _wait_stable(self, target: float) -> bool:
        """回 true 表示穩定完成；回 false 表示被停止。"""
        ok_span = 0.0
        t0 = time.time()
        while not self._stop:
            try:
                t = float(self.ctrl.read_temperature("A"))
            except Exception:
                t = float("nan")
            if t == t and abs(t - target) <= self.tol:
                ok_span += 0.5
            else:
                ok_span = 0.0
            self.progressed.emit(f"T={t:.3f} K, target={target:.3f} K, stable {ok_span:.1f}/{self.dwell}s")
            if ok_span >= self.dwell:
                return True
            time.sleep(0.5)
        return False

    def run(self):
        ok = True
        try:
            for i, sp in enumerate(self.setpoints, 1):
                if self._stop: ok = False; break
                # 設置輸出條件
                try:
                    # 模式 / 檔位 / 斜率 / 目標
                    self.ctrl.control_mode(1, "closed" if self.mode_closed else "open")
                    self.ctrl.set_heater_range(1, self.range_code)
                    self.ctrl.set_setpoint(1, sp)
                except Exception as e:
                    self.progressed.emit(f"[ERR] 設定輸出失敗：{e}")
                    ok = False; break

                self.progressed.emit(f"[{i}/{len(self.setpoints)}] 等待穩定到 {sp:.3f} K …")
                if not self._wait_stable(sp):
                    ok = False; break

                # 觸發一次掃描（交給主程式）
                self.progressed.emit("開始掃描…")
                self.scan_done_event.clear()
                self.request_scan_sig.emit()  # 由 MainWindow 接到後呼叫 ExperimentWidget.start_scan()

                # 等待掃描完成（MainWindow 在 scan_finished 時會 set 這個 event）
                while not self._stop and not self.scan_done_event.is_set():
                    time.sleep(0.2)

                if self._stop:
                    ok = False; break
                self.progressed.emit("本溫點掃描完成。")
        except Exception as e:
            self.progressed.emit(f"[ERR] 執行中斷：{e}")
            ok = False

        self.finished_seq.emit(ok)

# -------- 溫控頁 --------
class TempControlWidget(QtWidgets.QGroupBox):
    connectedChanged = QtCore.pyqtSignal(bool, str, str)
    # 提供給 MainWindow 連到掃描頁：自動序列才會用
    requestStartScan = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle("Temperature control")
        self.ctrl: TempControllerBase | None = None
        self.model = "32B"
        self.resource = ""
        self._scan_done_evt = threading.Event()
        self._seq_thread: TempSeqWorker | None = None

        v = QtWidgets.QVBoxLayout(self)

        # Header（常駐）
        hdr = QtWidgets.QHBoxLayout()
        self.cmb_model = QtWidgets.QComboBox(); self.cmb_model.addItems(["32B", "335", "336"])
        self.ed_res = QtWidgets.QLineEdit("GPIB0::12::INSTR")
        self.btn_re = QtWidgets.QPushButton("重新連線")
        hdr.addWidget(QtWidgets.QLabel("Model")); hdr.addWidget(self.cmb_model)
        hdr.addWidget(QtWidgets.QLabel("Resource")); hdr.addWidget(self.ed_res)
        hdr.addWidget(self.btn_re); hdr.addStretch(1)
        v.addLayout(hdr)

        self.lbl_conn = QtWidgets.QLabel("Offline")
        self.lbl_conn.setStyleSheet("color:#a00; font-weight:600;")
        hdr.addWidget(self.lbl_conn)

        # Body（連上才啟用）
        self.body = QtWidgets.QWidget(); v.addWidget(self.body)
        form = QtWidgets.QFormLayout(self.body)

        # 讀值模式
        row_mode = QtWidgets.QHBoxLayout()
        self.cmb_read = QtWidgets.QComboBox(); self.cmb_read.addItems(["Live", "On-demand"])
        self.btn_read_now = QtWidgets.QPushButton("讀取溫度"); self.btn_read_now.setEnabled(False)
        row_mode.addWidget(self.cmb_read); row_mode.addWidget(self.btn_read_now); row_mode.addStretch(1)
        wrap_mode = QtWidgets.QWidget(); wrap_mode.setLayout(row_mode)
        form.addRow("讀值模式", wrap_mode)

        # 即時溫度
        self.lbl_temp = QtWidgets.QLabel("—")
        form.addRow("T (K)", self.lbl_temp)

        # Setpoint / Range / Mode / PID
        self.spn_setp = QtWidgets.QDoubleSpinBox(); self.spn_setp.setRange(0.0, 500.0); self.spn_setp.setDecimals(3); self.spn_setp.setValue(300.0)
        form.addRow("Setpoint (K)", self.spn_setp)

        self.cmb_range = QtWidgets.QComboBox(); self.cmb_range.addItems(["0: OFF","1: Low","2: Mid","3: High"])
        form.addRow("Heater range", self.cmb_range)

        self.cmb_mode = QtWidgets.QComboBox(); self.cmb_mode.addItems(["closed","open"])
        form.addRow("Control mode", self.cmb_mode)

        row_pid = QtWidgets.QHBoxLayout()
        self.spn_p = QtWidgets.QDoubleSpinBox(); self.spn_p.setRange(0,1000); self.spn_p.setValue(10.0)
        self.spn_i = QtWidgets.QDoubleSpinBox(); self.spn_i.setRange(0,1000); self.spn_i.setValue(30.0)
        self.spn_d = QtWidgets.QDoubleSpinBox(); self.spn_d.setRange(0,1000); self.spn_d.setValue(0.0)
        row_pid.addWidget(QtWidgets.QLabel("P")); row_pid.addWidget(self.spn_p)
        row_pid.addWidget(QtWidgets.QLabel("I")); row_pid.addWidget(self.spn_i)
        row_pid.addWidget(QtWidgets.QLabel("D")); row_pid.addWidget(self.spn_d)
        row_pid.addStretch(1)
        wrap_pid = QtWidgets.QWidget(); wrap_pid.setLayout(row_pid)
        form.addRow("PID", wrap_pid)

        # 套用 + OUTMODE
        row_apply = QtWidgets.QHBoxLayout()
        self.btn_apply = QtWidgets.QPushButton("套用")
        self.btn_outmode = QtWidgets.QPushButton("Output mode…")
        row_apply.addWidget(self.btn_apply); row_apply.addStretch(1); row_apply.addWidget(self.btn_outmode)
        wrap_apply = QtWidgets.QWidget(); wrap_apply.setLayout(row_apply)
        form.addRow("", wrap_apply)

        # 自動變溫序列（可選）—— 一定要放進 self.body（被一起鎖住）
        grp = QtWidgets.QGroupBox("自動變溫序列（可選）", parent=self.body)
        g = QtWidgets.QFormLayout(grp)
        self.ed_list = QtWidgets.QLineEdit("20,30,40,50")
        self.spn_tol = QtWidgets.QDoubleSpinBox(); self.spn_tol.setRange(0.01, 5.0); self.spn_tol.setValue(0.2)
        self.spn_dwell = QtWidgets.QSpinBox(); self.spn_dwell.setRange(1, 600); self.spn_dwell.setValue(30)
        self.cmb_range2 = QtWidgets.QComboBox(); self.cmb_range2.addItems(["0: OFF","1: Low","2: Mid","3: High"])
        self.btn_seq_start = QtWidgets.QPushButton("開始序列")
        self.btn_seq_stop = QtWidgets.QPushButton("停止序列"); self.btn_seq_stop.setEnabled(False)
        self.txt_seq_log = QtWidgets.QPlainTextEdit(); self.txt_seq_log.setReadOnly(True); self.txt_seq_log.setFixedHeight(90)
        g.addRow("溫度列表 (K)", self.ed_list)
        g.addRow("穩定判據 Tol (K)", self.spn_tol)
        g.addRow("穩定時間 Dwell (s)", self.spn_dwell)
        g.addRow("Heater range", self.cmb_range2)
        row_seq = QtWidgets.QHBoxLayout(); row_seq.addWidget(self.btn_seq_start); row_seq.addWidget(self.btn_seq_stop); row_seq.addStretch(1)
        g.addRow("", QtWidgets.QWidget()); grp.setLayout(g)
        g.itemAt(g.rowCount()-1, g.FieldRole).widget().setLayout(row_seq)
        g.addRow(self.txt_seq_log)

        # 放到 body 的表單底下，而不是整頁最外層
        form.addRow(grp)

        # timer for live read
        self._timer = QtCore.QTimer(self); self._timer.setInterval(500)
        self._timer.timeout.connect(self._poll_temp)

        # signals
        self.btn_re.clicked.connect(self._on_reconnect)
        self.cmb_model.currentIndexChanged.connect(self._on_model_changed)
        self.cmb_read.currentIndexChanged.connect(self._on_read_mode)
        self.btn_read_now.clicked.connect(self._read_once)
        self.btn_apply.clicked.connect(self._on_apply)
        self.btn_outmode.clicked.connect(self._on_outmode_dialog)
        self.btn_seq_start.clicked.connect(self._start_seq)
        self.btn_seq_stop.clicked.connect(self._stop_seq)
        # 未連線 → 下半部鎖住
        self.body.setEnabled(False)
        
    # -------- 外部通知掃描完成（MainWindow 連過來呼叫）--------
    @QtCore.pyqtSlot()
    def notify_scan_finished(self):
        self._scan_done_evt.set()

    # -------- 連線 / UI 行為 --------    
    def _on_model_changed(self, _i):
        if self.resource:
            return
        m = self.cmb_model.currentText()
        if m == "32B": self.ed_res.setText("GPIB0::12::INSTR")
        elif m == "335": self.ed_res.setText("GPIB0::12::INSTR")
        elif m == "336": self.ed_res.setText("GPIB0::13::INSTR")
        
    def _attach(self, ctrl: TempControllerBase | None, model: str, resource: str):
        # 關舊連線
        if getattr(self, "ctrl", None):
            try: self.ctrl.close()
            except Exception: pass

        self.ctrl = ctrl
        self.model = model
        self.resource = resource

        is_ok = self.ctrl is not None  # 這裡就直接用是否有實例為準，不再額外判斷 identify

        # —— UI 解鎖／上鎖 —— #
        self.body.setEnabled(is_ok)
        self.btn_apply.setEnabled(is_ok)
        self.btn_read_now.setEnabled(is_ok and self.cmb_read.currentText() == "On-demand")

        # 狀態燈：綠/紅
        if is_ok:
            self.lbl_conn.setText("Online")
            self.lbl_conn.setStyleSheet("color:#080; font-weight:600;")
        else:
            self.lbl_conn.setText("Offline")
            self.lbl_conn.setStyleSheet("color:#a00; font-weight:600;")

        # Live poll timer
        if is_ok and self.cmb_read.currentText() == "Live":
            self._timer.start()
        else:
            self._timer.stop()
            self.lbl_temp.setText("—")

        # 只有 335/336 才能開 OUTMODE 對話框
        from drivers.temp import LakeShore335, LakeShore336
        self.btn_outmode.setEnabled(isinstance(self.ctrl, (LakeShore335, LakeShore336)))

    def _on_outmode_dialog(self):
        # 延遲匯入，避免任何 import 時期的 UI 實例化副作用
        from widgets.outmode_setup_dialog import OutmodeSetupDialog
        dlg = OutmodeSetupDialog(self.ctrl, self)
        dlg.exec_()

    def _on_reconnect(self):
        model = self.cmb_model.currentText()
        resource = self.ed_res.text().strip()
        ok = False
        ctrl = None
        try:
            ctrl = create_temp_controller(model, resource)
            ok = ctrl.identify_ok()
        except Exception:
            ok = False

        if ok and ctrl:
            self._attach(ctrl, model, resource)
            QtWidgets.QMessageBox.information(self, "Temp", "連接成功")
        else:
            if ctrl:
                try: ctrl.close()
                except Exception: pass
            self._attach(None, model, resource)
            QtWidgets.QMessageBox.warning(self, "Temp 連線失敗", "連線或身分確認失敗。請確認機型與 GPIB 位址。")

        # ⬇⬇⬇ 無論成功/失敗都通知 MainWindow 更新狀態列
        self.connectedChanged.emit(ok, model, resource)

    def _on_read_mode(self, _i):
        live = (self.cmb_read.currentText() == "Live")
        self.btn_read_now.setEnabled(not live and bool(self.ctrl))
        if self.ctrl and live:
            self._timer.start()
        else:
            self._timer.stop()

    def _poll_temp(self):
        if not self.ctrl: return
        try:
            t = self.ctrl.read_temperature("A")
            self.lbl_temp.setText(f"{t:.3f}")
        except Exception:
            pass

    def _read_once(self):
        if not self.ctrl: return
        try:
            t = self.ctrl.read_temperature("A")
            self.lbl_temp.setText(f"{t:.3f}")
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "讀取失敗", str(e))

    def _on_apply(self):
        if not self.ctrl: return
        try:
            self.ctrl.set_setpoint(1, float(self.spn_setp.value()))
            self.ctrl.set_heater_range(1, int(self.cmb_range.currentIndex()))
            self.ctrl.control_mode(1, self.cmb_mode.currentText())
            self.ctrl.set_pid(1, float(self.spn_p.value()), float(self.spn_i.value()), float(self.spn_d.value()))
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "套用失敗", str(e))

    # -------- 自動序列 --------
    def _parse_list(self) -> List[float]:
        txt = self.ed_list.text().strip()
        if not txt: return []
        vals = []
        for ch in txt.replace("，", ",").split(","):
            ch = ch.strip()
            if not ch: continue
            try: vals.append(float(ch))
            except Exception: pass
        return vals

    @QtCore.pyqtSlot()
    def _start_seq(self):
        if not self.ctrl:
            QtWidgets.QMessageBox.warning(self, "序列", "尚未連線。")
            return
        sps = self._parse_list()
        if not sps:
            QtWidgets.QMessageBox.warning(self, "序列", "溫度列表為空。")
            return
        if self._seq_thread and self._seq_thread.isRunning():
            QtWidgets.QMessageBox.information(self, "序列", "序列已在執行中。")
            return

        # 鎖一些控制，避免誤改
        for w in (self.ed_list, self.btn_seq_start):
            w.setEnabled(False)
        self.btn_seq_stop.setEnabled(True)
        self.txt_seq_log.clear()

        self._scan_done_evt.clear()
        self._seq_thread = TempSeqWorker(
            ctrl=self.ctrl,
            setpoints=sps,
            tolK=self.spn_tol.value(),
            dwell_s=self.spn_dwell.value(),
            range_code=self.cmb_range2.currentIndex(),
            mode_closed=True,
            scan_done_event=self._scan_done_evt,
            request_scan_sig=self.requestStartScan
        )
        self._seq_thread.progressed.connect(self._log_seq)
        self._seq_thread.finished_seq.connect(self._seq_done)
        self._seq_thread.start()

    @QtCore.pyqtSlot()
    def _stop_seq(self):
        if self._seq_thread and self._seq_thread.isRunning():
            self._seq_thread.stop()
        self.btn_seq_stop.setEnabled(False)

    @QtCore.pyqtSlot(str)
    def _log_seq(self, s: str):
        self.txt_seq_log.appendPlainText(s)

    @QtCore.pyqtSlot(bool)
    def _seq_done(self, ok: bool):
        self.txt_seq_log.appendPlainText("序列完成" if ok else "序列中止/失敗")
        for w in (self.ed_list, self.btn_seq_start):
            w.setEnabled(True)
        self.btn_seq_stop.setEnabled(False)
        self._seq_thread = None
