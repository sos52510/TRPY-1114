import numpy as np
from PyQt5 import QtCore, QtWidgets
from PyQt5.QtWidgets import QFileDialog
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
import os
from collections import deque
from workers import ScanWorker, AutoCheckWorker
from widgets.common_ui import MinStepHint
import time
from PyQt5 import QtGui

class ExperimentWidget(QtWidgets.QWidget):
    """控制頁：負責參數設定、掃描啟停、平均/自動存檔、載入舊平均。
    即時繪圖完全委派給 LivePlotWidget（由 MainWindow 傳入）。"""

    scan_started  = QtCore.pyqtSignal()
    scan_finished = QtCore.pyqtSignal()

    def __init__(self, lockin, live_widget, parent, motor, mapper):
        super().__init__(parent)
        self.lockin = lockin
        self.motor = motor
        self.mapper = mapper
        self.live_widget = live_widget  # LivePlotWidget 實例
        self.tab_widget = parent
        self.cal_table = None      # ★ 新增：存 [(idx_user, idx_phys), ...]

        # ---------------- 掃描/平均狀態 ----------------
        self.completed_runs = []   # [(ev, x, y), ...]
        self.current_ev, self.current_x, self.current_y = [], [], []
        self.pending_runs   = []   # 累積 N 次就平均存檔
        self.saved_files    = deque()
        self.save_dir       = "./backup"; os.makedirs(self.save_dir, exist_ok=True)
        self.batch_counter  = 0     # 已寫出平均檔批數
      
        # ---------------- 控件 ----------------
        self._build_controls()
        self._idx_known = False

        # 灰字幫手（若你已建立 lbl_res）
        self._res_hint = MinStepHint(self.motor, self.mapper, self.lbl_res, self)

        # 空白鍵暫停/續跑
        self._shortcut_pause = QtWidgets.QShortcut(QtGui.QKeySequence("Space"), self)
        self._shortcut_pause.activated.connect(self._on_toggle_pause)

    # -------------------------------------------------
    # 控件建構
    # -------------------------------------------------
    def _build_controls(self):
        # 參數 SpinBox
        self.spn_ev_start = QtWidgets.QDoubleSpinBox(); self.spn_ev_start.setRange(0.1,10.0); self.spn_ev_start.setDecimals(3); self.spn_ev_start.setValue(1.93); self.spn_ev_start.setSingleStep(0.001)
        self.spn_ev_end   = QtWidgets.QDoubleSpinBox(); self.spn_ev_end.setRange(0.1,10.0); self.spn_ev_end.setDecimals(3); self.spn_ev_end.setValue(2.0);  self.spn_ev_end.setSingleStep(0.001)
        self.spn_ev_step  = QtWidgets.QDoubleSpinBox(); self.spn_ev_step.setRange(0.001,1.0); self.spn_ev_step.setDecimals(3); self.spn_ev_step.setValue(0.001); self.spn_ev_step.setSingleStep(0.001)
        self.spn_repeat   = QtWidgets.QSpinBox();       self.spn_repeat.setRange(1,9999); self.spn_repeat.setValue(12)
        self.spn_wl_start = QtWidgets.QDoubleSpinBox(); self.spn_wl_start.setRange(100.0,3000.0); self.spn_wl_start.setValue(642.4); self.spn_wl_start.setSingleStep(0.1); self.spn_wl_start.setDecimals(1)
        self.spn_wl_end   = QtWidgets.QDoubleSpinBox(); self.spn_wl_end.setRange(100.0,3000.0); self.spn_wl_end.setValue(619.9); self.spn_wl_end.setSingleStep(0.1); self.spn_wl_end.setDecimals(1)
        self.spn_save_every = QtWidgets.QSpinBox(); self.spn_save_every.setRange(1,999); self.spn_save_every.setValue(3)
        self.spn_keep_files = QtWidgets.QSpinBox(); self.spn_keep_files.setRange(1,999); self.spn_keep_files.setValue(3)
        self.spn_wl_set = QtWidgets.QDoubleSpinBox(); self.spn_wl_set.setRange(100,3000); self.spn_wl_set.setDecimals(1); self.spn_wl_set.setValue(619.9); self.spn_wl_set.setSingleStep(0.1)
        self.spn_ev_set = QtWidgets.QDoubleSpinBox(); self.spn_ev_set.setRange(0.1,10.0); self.spn_ev_set.setDecimals(3); self.spn_ev_set.setValue(2.0); self.spn_ev_set.setSingleStep(0.001)
        self.spn_idx_now = QtWidgets.QSpinBox()
        self.spn_idx_now.setRange(99, 999)              # -1 當作「尚未設定」
        self.spn_idx_now.setSpecialValueText("— Not configured —")
        self.spn_idx_now.setValue(99)                   # 預設顯示「— Not configured —」
        self.mapper.l0 = self.spn_wl_start.value()
        self.mapper.dl = abs(self.spn_wl_start.value() - self.spn_wl_end.value()) / (self.spn_ev_end.value()-self.spn_ev_start.value()) * self.spn_ev_step.value() * 1239.84193 / (self.spn_ev_start.value()**2)   # 若覺得複雜可手動填
        
        # 按鈕
        self.btn_start = QtWidgets.QPushButton("Start scan")
        self.btn_resume = QtWidgets.QPushButton("Resume scan (currently unavailable)")
        self.btn_resume.setEnabled(False)
        self.btn_save  = QtWidgets.QPushButton("Manually save averaged data…")
        self.btn_load  = QtWidgets.QPushButton("Load averaged data file…")
        self.btn_sel_dir = QtWidgets.QPushButton("Select directory…")
        self.lbl_dir = QtWidgets.QLabel(self.save_dir)
        self.btn_autocheck = QtWidgets.QPushButton("Auto Check")
        self.btn_goto = QtWidgets.QPushButton("Go")

        self._ctrl_widgets = [self.spn_ev_start, self.spn_ev_end, self.spn_ev_step, self.spn_repeat,self.spn_wl_start, self.spn_wl_end, self.spn_save_every, self.spn_keep_files,self.btn_save, self.btn_load, self.btn_sel_dir]

        # ---- 版面：參數格 ----
        param_w = QtWidgets.QWidget(); grid = QtWidgets.QGridLayout(param_w)
        grid.setVerticalSpacing(2); grid.setContentsMargins(4,4,4,4)
        grid.addWidget(QtWidgets.QLabel("Initial energy (eV)"),1,0); grid.addWidget(self.spn_ev_start,2,0)
        grid.addWidget(QtWidgets.QLabel("Final energy (eV)"),1,1); grid.addWidget(self.spn_ev_end,2,1)
        grid.addWidget(QtWidgets.QLabel("Scan step size (eV)"),1,2)
        grid.addWidget(QtWidgets.QLabel("Number of scan iterations"),1,3);      grid.addWidget(self.spn_repeat,2,3)
        grid.addWidget(QtWidgets.QLabel("Initial wavelength (nm)"),3,0); grid.addWidget(self.spn_wl_start,4,0)
        grid.addWidget(QtWidgets.QLabel("Final wavelength (nm)"),3,1); grid.addWidget(self.spn_wl_end,4,1)
        grid.addWidget(QtWidgets.QLabel("Auto-save interval (every N scans)"),3,2); grid.addWidget(self.spn_save_every,4,2)
        grid.addWidget(QtWidgets.QLabel("Auto-save retention count"),3,3);     grid.addWidget(self.spn_keep_files,4,3)
        row = 5
        grid.addWidget(QtWidgets.QLabel("Target wavelength (nm)"), row,0); grid.addWidget(self.spn_wl_set,row+1,0)
        grid.addWidget(QtWidgets.QLabel("Target energy (eV)"), row,1); grid.addWidget(self.spn_ev_set,row+1,1)
        grid.addWidget(QtWidgets.QLabel("Move to target wavelength"),     row,2); grid.addWidget(self.btn_goto,row+1,2)
        grid.addWidget(QtWidgets.QLabel("Counter position"),     row,3); grid.addWidget(self.spn_idx_now,row+1,3)
        # 灰字提示（搬到 1,2，並和 →points 互換）
        self.lbl_res = QtWidgets.QLabel("Min step = — nm")
        self.lbl_res.setStyleSheet("color:#888; font-size:14px;")
        grid.addWidget(self.lbl_res, 1, 2, alignment=QtCore.Qt.AlignRight)

         # 讓「Scan step spinbox」與「→ points」同一格，而且彼此更貼近
        self.lbl_pts = QtWidgets.QLabel("→ — points")

        cell_step = QtWidgets.QWidget()
        cell_step.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Preferred)  # 這行確保不被撐開
        h = QtWidgets.QHBoxLayout(cell_step)
        h.setContentsMargins(4, 0, 0, 0)
        h.setSpacing(3)  # 想更貼可改成 2 或 1
        h.setAlignment(QtCore.Qt.AlignLeft)  # 兩個元件靠左緊貼

        # SpinBox
        self.spn_ev_step.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Fixed)
        self.spn_ev_step.setMinimumWidth(210)                 # 框大一點
        self.spn_ev_step.valueChanged.connect(self._update_res_hint)
        # 「→ points」緊跟在右側，留一點點左邊距避免貼死
        self.lbl_pts.setContentsMargins(4, 0, 0, 0)
        #（可選）字變淡一點
        # self.lbl_pts.setStyleSheet("color:#666;")

        h.addWidget(self.spn_ev_step)
        h.addWidget(self.lbl_pts)

        grid.addWidget(cell_step, 2, 2)  # 仍放在 (2,2) 同一格

        # 按鈕列
        btn_row = QtWidgets.QHBoxLayout(); btn_row.addStretch();
        for b in (self.btn_save,self.btn_load,self.btn_sel_dir,self.lbl_dir): btn_row.addWidget(b)
        btn_row.addStretch(); grid.addLayout(btn_row,0,0,1,4)
        param_w.setFixedHeight(200); param_w.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)

        # ---- 儲存路徑顯示 ----
        row_start = QtWidgets.QHBoxLayout()
        row_start.addStretch(); row_start.addWidget(self.btn_start);row_start.addWidget(self.btn_resume); row_start.addStretch()
        row_start.insertWidget(1, self.btn_autocheck)   # 就放在開始掃描左側
        
        # ---- 主垂直版面 ----
        vbox = QtWidgets.QVBoxLayout(self)
        vbox.addWidget(param_w)
        vbox.addLayout(row_start)
        self.canvas_avg = FigureCanvas(Figure(figsize=(4,2.5)))
        self.ax_avg = self.canvas_avg.figure.add_subplot(111)
        vbox.addWidget(self.canvas_avg)

        # 事件連線
        self.btn_start.clicked.connect(self.start_scan)
        self.btn_save .clicked.connect(self.save_data_dialog)
        self.btn_load .clicked.connect(self.load_avg_file)
        self.btn_sel_dir.clicked.connect(self.choose_save_dir)
        self.btn_resume.clicked.connect(self.resume_scan)

        self.spn_ev_start.valueChanged.connect(self.update_from_energy)
        self.spn_ev_end  .valueChanged.connect(self.update_from_energy)
        self.spn_wl_start.valueChanged.connect(self.update_from_wavelength)
        self.spn_wl_end  .valueChanged.connect(self.update_from_wavelength)

        self.btn_autocheck.clicked.connect(self.auto_check)
        self.btn_goto.clicked.connect(self.goto_target)
        self.motor.positionChanged.connect(self._on_motor_pos)
        self.motor.hitLimit.connect(self._on_limit)
        self.spn_idx_now.editingFinished.connect(self._on_idx_edit)

        self.spn_ev_start.valueChanged.connect(self._update_point_hint)
        self.spn_ev_end.valueChanged.connect(self._update_point_hint)
        self.spn_ev_step.valueChanged.connect(self._update_point_hint)
        self._update_point_hint()

        
        # 進度條：顯示 idx 或百分比
        self.prg_goto = QtWidgets.QProgressBar()
        self.prg_goto.setRange(0, 100)              # 0-100 %
        self.prg_goto.setValue(0)
        self.prg_goto.setTextVisible(True)
        vbox.addWidget(self.prg_goto)               # 加在平均小圖下面

        #馬達單位換算
        self.spn_wl_set.valueChanged.connect(
            lambda v: self.spn_ev_set.setValue(1239.84193/v))
        self.spn_ev_set.valueChanged.connect(
            lambda v: self.spn_wl_set.setValue(1239.84193/v))

        # 參數變動時更新提示
        for w in (self.spn_ev_start, self.spn_ev_end, self.spn_ev_step, self.spn_wl_start, self.spn_wl_end):
            w.valueChanged.connect(self._update_res_hint)

        # 讓 widget 能接到空白鍵
        self.setFocusPolicy(QtCore.Qt.StrongFocus)  # NEW

        # 共用灰字小幫手
        self._res_hint = MinStepHint(self.motor, self.mapper, self.lbl_res, self)
        # 任何會影響最小步距的事件都刷新（能接就接；不存在就略過）
        try: self.spn_ev_step.valueChanged.connect(self._res_hint.update)
        except Exception: pass
        if hasattr(self, "settings_applied"):
            try: self.settings_applied.connect(self._res_hint.update)
            except Exception: pass
        if hasattr(self, "mapper_loaded"):
            try: self.mapper_loaded.connect(self._res_hint.update)
            except Exception: pass
        if hasattr(self, "move_finished"):
            try: self.move_finished.connect(self._res_hint.update)
            except Exception: pass

    def _on_toggle_pause(self):
        w = getattr(self, "worker", None)
        if not w or not hasattr(w, "set_paused") or not hasattr(w, "is_paused"):
            return

        # 反轉暫停狀態
        paused = not w.is_paused()
        w.set_paused(paused)

        # 只有「要暫停」時才送急停，確保馬達立刻停下（避免 overshoot）
        if paused:
            try:
                self.motor.send_raw("X",  expect_reply=False)  # 停 Grating（依你韌體）
                self.motor.send_raw("NX", expect_reply=False)  # 停 NDF
            except Exception:
                pass

        # （可選）更新 UI 狀態顯示
        try:
            self.lbl_status.setText("Paused" if paused else "Running")
        except Exception:
            pass

    # NEW
    def keyPressEvent(self, e):
        if e.key() == QtCore.Qt.Key_Space:
            # 立刻停 + 丟棄當輪
            try:
                self.motor.abort_all()
            except Exception:
                pass
            if hasattr(self, "worker") and self.worker.isRunning():
                self.worker.requestInterruption(); self.worker.wait()
            # 丟棄當輪資料
            self.current_ev.clear(); self.current_x.clear(); self.current_y.clear()
            # 解鎖 UI
            self.btn_start.setEnabled(True); self.live_widget.btn_stop.setEnabled(False)
            e.accept(); return
        super().keyPressEvent(e)

    # NEW：解析度提示（僅顏色，不更改你的點列）
    def _update_res_hint(self):
        try:
            # 以當前起訖 λ 的中點近似
            wl_s = float(self.spn_wl_start.value())
            wl_e = float(self.spn_wl_end.value())
            wl_mid = 0.5*(wl_s + wl_e)
            if self.mapper.point_count() >= 2:
                idx_f = float(self. _idx_from_nm_safe(wl_mid))
                i0 = int(max(min(idx_f, 998), 0))
                nm0 = float(self.mapper.nm_from_idx(i0))
                nm1 = float(self.mapper.nm_from_idx(i0+1))
                dl_min = abs(nm1 - nm0)
            else:
                dl_min = self.motor.nm_per_idx()
        except Exception:
            dl_min = self.motor.nm_per_idx()

        # 由 eV 步距估等效 nm：dλ ≈ (1240/e^2)·dE，在中點估
        ev_mid = float(self.spn_ev_start.value()+self.spn_ev_end.value())/2.0
        dev = float(self.spn_ev_step.value())
        dlam = abs(1240.0/(ev_mid*ev_mid) * dev) if ev_mid>0 else 0.0

        color = "#888"
        if dlam < 1.0 * dl_min: color = "#d00"
        elif dlam < 1.5 * dl_min: color = "#d70"
        self.lbl_res.setText(f"Min step ≈ {dl_min:.3f} nm")
        self.lbl_res.setStyleSheet(f"color:{color}; font-size:10px;")

    # NEW：安全反算（校正優先；越界用理論）
    def _idx_from_nm_safe(self, nm: float) -> int:
        try:
            return int(round(self.mapper.idx_from_nm(nm)))
        except Exception:
            # 範圍外 → 以邊界等效延伸
            try:
                nm_min = float(np.min(self.mapper.nm_arr))
                nm_max = float(np.max(self.mapper.nm_arr))
                nm_clip = min(max(nm, nm_min), nm_max)
                idx_b = float(self.mapper.idx_from_nm(nm_clip))
                nm_per_idx = self.motor.nm_per_idx()
                idx = idx_b + round((nm - nm_clip)/nm_per_idx)
                return int(idx)
            except Exception:
                # 完全沒有校正 → 直接理論
                nm_per_idx = self.motor.nm_per_idx()
                return int(round(nm / nm_per_idx))
            
    def _on_motor_pos(self, val: int) -> None:
        self._idx_known = True
        self.spn_idx_now.setValue(val)

    def _on_idx_edit(self) -> None:
        self._idx_known = True
        self.motor.position = self.spn_idx_now.value()

    def _on_limit(self, idx: int) -> None:
        QtWidgets.QMessageBox.warning(self, "觸及極限", f"位置 {idx} 超出安全範圍")

    def _update_point_hint(self):
        ev_s = self.spn_ev_start.value()
        ev_e = self.spn_ev_end.value()
        stp  = self.spn_ev_step.value()
        if stp > 0 and ev_e > ev_s:
            n = int(np.floor((ev_e - ev_s) / stp) + 1)
            self.lbl_pts.setText(f"→ {n} points")
        else:
            self.lbl_pts.setText("→ — points")

    def _check_ready(self) -> bool:
        if not self._idx_known:
            QtWidgets.QMessageBox.warning(self, "Unknown counter", "Please enter the current counter position first！")
            return False
        if not getattr(self.mapper, "loaded", False):
            QtWidgets.QMessageBox.warning(self, "Calibration not loaded", "Please navigate to the “Motor Calibration” tab first to enter or load the calibration file.")
            return False
        return True

    def goto_target(self):
        if not self._check_ready() or self.cal_table is None:
            return
        # λ/eV → idx_user → idx_phys (校正)
        lam_target = self.spn_wl_set.value()
        idx_target = int(round(self. _idx_from_nm_safe(lam_target)))
        self._goto_with_progress(idx_target)
    
    def _goto_with_progress(self, idx_target: int):
        """單一指令到位；進度條以預估時間更新，不再切成多段 waypoint。"""
        idx_origin = int(self.motor.position)
        if idx_origin == idx_target:
            self.prg_goto.setRange(0, 100)
            self.prg_goto.setValue(100)
            return

        # ---- 估算移動時間（沿用 driver 的邏輯）----
        pulses_per_idx = float(getattr(self.motor, "_pulses_per_idx", 1.0) or 1.0)
        pulse_time_s   = float(getattr(self.motor, "_pulse_time_s", 0.008) or 0.008)  # ~ms/step
        delta_pulses   = abs(int(round((idx_target - idx_origin) * pulses_per_idx)))
        est = delta_pulses * max(pulse_time_s, 0.00008) + 2.5   # 與 driver 的 est 同步

        # ---- 進度條（0~99 由計時器推進；完成時設 100）----
        self.prg_goto.setRange(0, 100)
        self.prg_goto.setValue(0)

        # 背景執行 motor.goto(target)
        self._goto_thread = QtCore.QThread(self)
        self._goto_worker = GotoWorker(self.motor, idx_target)  # 新版建構子需要 target
        self._goto_worker.moveToThread(self._goto_thread)
        self._goto_thread.started.connect(self._goto_worker.run)

        # 依時間推進（避免切段重送命令）
        self._goto_timer = QtCore.QTimer(self)
        self._goto_timer.setInterval(50)  # 20 Hz
        t0 = time.monotonic()

        def _tick():
            if est <= 0:
                self.prg_goto.setValue(99 if self._goto_thread.isRunning() else 100)
                return
            ratio = (time.monotonic() - t0) / est
            v = 99 if (ratio >= 0.99 and self._goto_thread.isRunning()) else int(max(0, min(99, ratio * 100)))
            self.prg_goto.setValue(v)

        self._goto_timer.timeout.connect(_tick)
        self._goto_timer.start()

        def _finish_ok():
            # 停計時器 → 進度條=100 → 清理 thread/worker
            if getattr(self, "_goto_timer", None):
                try:
                    self._goto_timer.stop()
                    self._goto_timer.deleteLater()
                except Exception:
                    pass
                self._goto_timer = None
            self.prg_goto.setValue(100)
            if getattr(self, "_goto_worker", None):
                self._goto_worker.deleteLater()
                self._goto_worker = None
            self._goto_thread.quit()

        self._goto_worker.finished.connect(_finish_ok)

        def _finish_thread():
            if getattr(self, "_goto_thread", None) is not None:
                self._goto_thread.deleteLater()
                self._goto_thread = None

        self._goto_thread.finished.connect(_finish_thread)

        def _on_err(msg: str):
            if getattr(self, "_goto_timer", None):
                try:
                    self._goto_timer.stop()
                    self._goto_timer.deleteLater()
                except Exception:
                    pass
                self._goto_timer = None
            QtWidgets.QMessageBox.warning(self, "GO 發生錯誤", msg)

        self._goto_worker.error.connect(_on_err)
        self._goto_thread.start()
            
    @QtCore.pyqtSlot(list)
    def set_calibration(self, tbl_nm_phys):
        ev_s, step = self.spn_ev_start.value(), self.spn_ev_step.value()
        tbl = []
        for nm, phys in tbl_nm_phys:
            ev = 1239.84193 / nm
            user_idx = int(round((ev - ev_s) / step))
            tbl.append((user_idx, phys))
        self.cal_table = sorted(tbl, key=lambda t: t[0])
        try:
            self._update_res_hint()  # 立刻刷新實驗頁灰字
        except Exception:
            pass
            
    # -------------------------------------------------
    # 單位換算
    # -------------------------------------------------
    def update_from_energy(self):
        self.spn_wl_start.blockSignals(True); self.spn_wl_end.blockSignals(True)
        self.spn_wl_start.setValue(1239.84193/self.spn_ev_start.value())
        self.spn_wl_end.setValue(1239.84193/self.spn_ev_end.value())
        self.spn_wl_start.blockSignals(False); self.spn_wl_end.blockSignals(False)

    def update_from_wavelength(self):
        self.spn_ev_start.blockSignals(True); self.spn_ev_end.blockSignals(True)
        self.spn_ev_start.setValue(1239.84193/self.spn_wl_start.value())
        self.spn_ev_end.setValue(1239.84193/self.spn_wl_end.value())
        self.spn_ev_start.blockSignals(False); self.spn_ev_end.blockSignals(False)

    # -------------------------------------------------
    # 掃描控制
    # -------------------------------------------------
    def start_scan(self) -> None:
        # 基本檢查（含 mapper 是否已載入、馬達/lock-in 是否就緒等）
        if not self._check_ready():
            return

        # ---- 讀 UI 參數 ----
        ev_s  = float(self.spn_ev_start.value())
        ev_e  = float(self.spn_ev_end.value())
        step_in = float(self.spn_ev_step.value())
        if step_in == 0.0:
            step_in = 0.01  # 最小保底

        # 根據起訖決定步距符號，避免「方向」影響網格指紋
        direction = 1.0 if ev_e >= ev_s else -1.0
        step = abs(step_in) * direction

        # ---- 建立能量網格（避免 arange 漂移）----
        if ev_e == ev_s:
            ev_arr = np.array([ev_s], dtype=float)
        else:
            n_pts = int(np.floor(abs(ev_e - ev_s) / abs(step)) + 1)
            # 極端情況：步距大到只剩一點，也允許（但提示使用者可能不合預期）
            if n_pts <= 0:
                QtWidgets.QMessageBox.warning(self, "步距錯誤", "請確認起迄能量與步距")
                return
            ev_arr = ev_s + step * np.arange(n_pts, dtype=float)

        # ---- eV -> nm -> idx ----
        # 0 eV 沒意義；正常設定不會有，但仍保險過濾
        if np.any(ev_arr == 0):
            QtWidgets.QMessageBox.warning(self, "能量錯誤", "能量網格包含 0 eV，請調整設定")
            return
        lam_arr = 1239.84193 / ev_arr  # eV → nm
        try:
            idx_arr = [int(round(self. _idx_from_nm_safe(l))) for l in lam_arr]
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "校正錯誤", str(e))
            return

        # ---- 重複次數 ----
        repeat = int(self.spn_repeat.value())
        if repeat <= 0:
            QtWidgets.QMessageBox.warning(self, "次數錯誤", "Repeat 次數需 ≥ 1")
            return

        # ---- 新一輪掃描的「網格指紋」：避免不同點數混用 ----
        # 使用「區間(min,max) + |step_in| + 點數」作為指紋，不受方向影響
        grid_key = (
            round(min(ev_s, ev_e), 9),
            round(max(ev_s, ev_e), 9),
            round(abs(self.spn_ev_step.value()), 9),
            int(ev_arr.size),
        )
        if getattr(self, "_last_grid_key", None) != grid_key:
            # 換設定了：清空平均、清空待存、重置繪圖
            if not hasattr(self, "completed_runs"):
                self.completed_runs = []
            if not hasattr(self, "pending_runs"):
                self.pending_runs = []
            self.completed_runs.clear()
            self.pending_runs.clear()
            self.live_widget.reset_plot()
            self._last_grid_key = grid_key

        # ---- 清空本輪暫存 ----
        if not hasattr(self, "current_ev"):
            self.current_ev, self.current_x, self.current_y = [], [], []
        self.current_ev.clear()
        self.current_x.clear()
        self.current_y.clear()

        # ---- 建立與註冊 worker ----
        ndf_lock = None
        try:
            ndf = getattr(self.window(), "ndf_panel", None)
            if ndf and ndf.chk_run_scan.isChecked():
                ndf_lock = dict(
                    setpoint=float(ndf.spn_set.value()),
                    tol_pct=float(ndf.spn_tol.value()),
                    coarse=int(ndf.spn_coa.value()),
                    fine=int(ndf.spn_fin.value()),
                    poll_ms=int(ndf.spn_poll.value()),
                )
        except Exception:
            pass
        self.worker = ScanWorker(self.lockin, self.motor, idx_arr, ev_arr, repeat, self, ndf_lock=ndf_lock)

        win = self.window()
        if not hasattr(win, "threads"):
            win.threads = set()
        win.threads.add(self.worker)

        self.worker.point_ready.connect(self.on_point)
        self.worker.run_complete.connect(self.on_run_complete)
        self.worker.finished.connect(self.on_worker_finish)

        # ---- 掃描前 UI/圖表準備 ----
        # total_runs/total_pts 僅更新數值；reset_plot 已在換網格時做過，避免重複清掉平均
        self.live_widget.total_runs = repeat
        self.live_widget.total_pts  = int(ev_arr.size)

        # 鎖住控制欄、打開 STOP
        for w in self._ctrl_widgets:
            w.setEnabled(False)
        self.live_widget.btn_stop.setEnabled(True)
        self.btn_start.setEnabled(False)

        # 跳到「Real-time plot」分頁
        self.tab_widget.setCurrentWidget(self.live_widget)

        # 發出 scan_started（若外部有記錄/紀錄檔前置邏輯）
        self.scan_started.emit()

        # ---- 開始 ----
        self.worker.start()

    def stop_scan(self):
        if hasattr(self,"worker") and self.worker.isRunning():
            try: self.motor.abort_all()
            except Exception: pass
            self.worker.requestInterruption(); self.worker.wait()
        self.btn_start.setEnabled(True); self.live_widget.btn_stop.setEnabled(False)
        self.live_widget.reset_plot()
        self._switch_to_ctrl_and_load()

    def resume_scan(self):
        if hasattr(self, "worker") and self.worker.isRunning():
            return
        if not self._check_ready():
            return
        # 直接重建「完整一輪」的點列，從第一點開始
        wl_s = float(self.spn_wl_start.value()); wl_e = float(self.spn_wl_end.value())
        dev  = float(self.spn_ev_step.value())
        # 你原本的產點邏輯保持；下面僅示意用 _idx_from_nm_safe
        ev_arr = np.arange(self.spn_ev_start.value(), self.spn_ev_end.value()+1e-12, dev)
        idx_arr = [self._idx_from_nm_safe(1240.0/e) for e in ev_arr]
        repeat_left = self.spn_repeat.value()  # 從第一輪算起

        ndf_lock = None
        try:
            ndf = getattr(self.window(), "ndf_panel", None)
            if ndf and ndf.chk_run_scan.isChecked():
                ndf_lock = dict(
                    setpoint=float(ndf.spn_set.value()),
                    tol_pct=float(ndf.spn_tol.value()),
                    coarse=int(ndf.spn_coa.value()),
                    fine=int(ndf.spn_fin.value()),
                    poll_ms=int(ndf.spn_poll.value()),
                )
        except Exception:
            pass
        self.worker = ScanWorker(self.lockin, self.motor, idx_arr, ev_arr, repeat_left, self, ndf_lock=ndf_lock)

        getattr(self.window(), "threads", set()).add(self.worker)
        self.worker.point_ready.connect(self.on_point)
        self.worker.run_complete.connect(self.on_run_complete)
        self.worker.finished.connect(self.on_worker_finish)
        self.worker.start()
        self.tab_widget.setCurrentWidget(self.live_widget)

    def _scan_idx_range(self) -> tuple[int, int] | None:
        """
        依 GUI 輸入的 ev_start / ev_end，把掃描範圍轉成
        (idx_min, idx_max)。若校正不足會跳對話框並回傳 None。
        """
        ev_s = self.spn_ev_start.value()
        ev_e = self.spn_ev_end.value()

        lam_s = 1240.0 / ev_s   # eV → nm
        lam_e = 1240.0 / ev_e

        try:
            idx_s = self. _idx_from_nm_safe(lam_s)
            idx_e = self. _idx_from_nm_safe(lam_e)
        except ValueError as err:
            QtWidgets.QMessageBox.critical(
                self, "Auto-Check",
                f"掃描範圍 ({ev_s:.3f}–{ev_e:.3f} eV) 超出校正範圍：\n{err}"
            )
            return None

        return (min(idx_s, idx_e), max(idx_s, idx_e))
    
    def auto_check(self) -> None:
        """
        預跑一次『本次掃描 eV 範圍』對應的物理 index，
        確認馬達來回沒脫步也沒 ERR。跑完自動解鎖 UI。
        """
        # 0) 基本檢查（校正有沒有載入、馬達有沒有連線…）
        if not self._check_ready():
            return

        # 1) 依 GUI eV 欄位→算出 (idx_min, idx_max)
        rng = self._scan_idx_range()
        if rng is None:           # 超出校正範圍, 已跳對話框
            return
        idx0, idx1 = rng

        # 2) 鎖 UI、重置進度條
        self._lock_ctrl(True)
        self.prg_goto.setRange(0, 100)
        self.prg_goto.setValue(0)

        # 3) 啟動 AutoCheckWorker
        self.workerAC = AutoCheckWorker(self.motor, idx0, idx1)
        self.workerAC.progress.connect(self.prg_goto.setValue)
        self.workerAC.finished.connect(self._ac_done)

        # 讓 MainWindow 能一次收掉所有執行緒（選做，但建議加）
        getattr(self.window(), "threads", set()).add(self.workerAC)

        self.workerAC.start()

        
    def _ac_done(self, msg: str) -> None:
        """Auto-Check 結束時呼叫：解鎖 UI、清進度、提示結果。"""
        self._lock_ctrl(False)
        self.prg_goto.setValue(0)
        self.workerAC = None
        if msg:   # Worker 回傳錯誤字串
            QtWidgets.QMessageBox.critical(self, "Auto-Check failed", msg)
        else:
            QtWidgets.QMessageBox.information(self, "Auto-Check", "done！")

    def _lock_ctrl(self, on):
        for w in self._ctrl_widgets+[self.btn_start,self.btn_resume,self.btn_autocheck]:
            w.setEnabled(not on)
        self.live_widget.btn_stop.setEnabled(not on)

    def set_lockin(self, lockin):
        """切換 Lock-in 實例（從主視窗呼叫）。"""
        self.lockin = lockin
        
    # -------------------------------------------------
    # 執行緒信號
    # -------------------------------------------------
    def on_point(self, ev, x_n, y_n, edc):
        self.current_ev.append(ev); self.current_x.append(x_n); self.current_y.append(y_n)
        # 傳給圖頁
        self.live_widget.point_updated.emit(ev,x_n,y_n,edc)

    def on_run_complete(self, ev_arr, x_arr, y_arr):
        # 保存本輪資料
        self.completed_runs.append((np.asarray(ev_arr), x_arr, y_arr))
        # 更新平均線
        self.live_widget.update_average(self.completed_runs)
        # 累積待存
        self.pending_runs.append((ev_arr, x_arr, y_arr))
        if len(self.pending_runs) >= self.spn_save_every.value():
            self._save_average_file(); self.pending_runs.clear()
        # 通知圖頁下一輪 live 線
        self.live_widget.start_new_run()

    def on_worker_finish(self):
        self.btn_start.setEnabled(True); self.live_widget.btn_stop.setEnabled(False)
        self._switch_to_ctrl_and_load()

    def _switch_to_ctrl_and_load(self):
        """跳回控制分頁，並把最新平均畫到小圖"""
        self.scan_finished.emit()  # _switch_to_ctrl_and_load 內
        # ① 找到 QTabWidget
        tab = self.parentWidget()
        while tab and not isinstance(tab, QtWidgets.QTabWidget):
            tab = tab.parentWidget()
        if tab:
            tab.setCurrentWidget(self)          # 切到控制分頁

        # ② 把「最後一次有效平均」畫到 ax_avg（只用 completed_runs，不含當前未完成 live）
        self.ax_avg.clear()
        if self.completed_runs:
            # 以點數最多的一組能量網格當參考，其他 run 線性內插，NaN 自動略過
            ev_ref = max(self.completed_runs, key=lambda r: len(r[0]))[0]
            Xs, Ys = [], []
            for ev, x, y in self.completed_runs:
                xi = np.interp(ev_ref, ev, x, left=np.nan, right=np.nan)
                yi = np.interp(ev_ref, ev, y, left=np.nan, right=np.nan)
                Xs.append(xi); Ys.append(yi)
            xs = np.vstack(Xs); ys = np.vstack(Ys)
            x_avg = np.nanmean(xs, axis=0); y_avg = np.nanmean(ys, axis=0)
            mask = np.isfinite(ev_ref) & np.isfinite(x_avg) & np.isfinite(y_avg)
            evp, xp, yp = ev_ref[mask], x_avg[mask], y_avg[mask]

            self.ax_avg.plot(evp, xp, "--b", label="X/EDC avg")
            self.ax_avg.plot(evp, yp, "--r", label="Y/EDC avg")
            self.ax_avg.legend(); self.ax_avg.grid(True)
            self.ax_avg.relim(); self.ax_avg.autoscale_view()
            self.canvas_avg.draw_idle()

        for w in self._ctrl_widgets:
            w.setEnabled(True)
        self.btn_resume.setEnabled(True)



    # -------------------------------------------------
    # 檔案 I/O
    # -------------------------------------------------
    def _save_average_file(self):
        """把 pending_runs 求平均後寫成 .asc，並做 FIFO 刪檔"""
        if not self.pending_runs:
            return
        
        # 對齊：以最長那一組 ev 當參考，其他 run 線性內插；缺的用 NaN
        ev_ref = max(self.pending_runs, key=lambda r: len(r[0]))[0]
        Xs, Ys = [], []
        for ev_i, x_i, y_i in self.pending_runs:
            xi = np.interp(ev_ref, ev_i, x_i, left=np.nan, right=np.nan)
            yi = np.interp(ev_ref, ev_i, y_i, left=np.nan, right=np.nan)
            Xs.append(xi); Ys.append(yi)
        xs = np.vstack(Xs); ys = np.vstack(Ys)
        x_m = np.nanmean(xs, axis=0); y_m = np.nanmean(ys, axis=0)

        # 只寫有效點（濾掉全 NaN）
        mask = np.isfinite(ev_ref) & np.isfinite(x_m) & np.isfinite(y_m)
        ev = ev_ref[mask]; x_m = x_m[mask]; y_m = y_m[mask]
        if len(ev) == 0:
            return  # 全是 NaN 就先不存

        # 批次計數器 → 檔名 = 掃描次數 .asc
        self.batch_counter += 1
        N = self.spn_save_every.value()
        scans_done = self.batch_counter * N
        fname = f"{scans_done}.asc"
        fpath = os.path.join(self.save_dir, fname)

        # 二欄區塊：energy X/EDC ；空行；energy Y/EDC
        lines = ["energy\tX/EDC\n"]
        for e, x in zip(ev, x_m):
            lines.append(f"{e:.6e}\t{x:.6e}\n")
        lines.append("\n")
        lines.append("energy\tY/EDC\n")
        for e, y in zip(ev, y_m):
            lines.append(f"{e:.6e}\t{y:.6e}\n")
        with open(fpath, "w", encoding="utf-8") as f:
            f.writelines(lines)
        print(f"[SAVE] {fpath}")

        # FIFO 刪舊檔
        self.saved_files.append(fpath)
        M = self.spn_keep_files.value()
        while len(self.saved_files) > M:
            old = self.saved_files.popleft()
            try:
                os.remove(old); print(f"[DEL ] {old}")
            except FileNotFoundError:
                pass

    def save_data_dialog(self):
        """手動把目前平均寫檔 (.asc)"""
        if not self.completed_runs:
            QtWidgets.QMessageBox.warning(self, "尚無資料", "請先完成至少一次掃描"); return
        ev, xs, ys = self.completed_runs[-1]
        fn, _ = QFileDialog.getSaveFileName(self, "另存平均檔", "avg.asc", "ASC Files (*.asc)")
        if not fn:
            return
        lines = ["energy\tX/EDC\n"]
        for e, x in zip(ev, xs): lines.append(f"{e:.6e}\t{x:.6e}\n")
        lines.append("\n")
        lines.append("energy\tY/EDC\n")
        for e, y in zip(ev, ys): lines.append(f"{e:.6e}\t{y:.6e}\n")
        with open(fn, "w", encoding="utf-8") as f:
            f.writelines(lines)

    def choose_save_dir(self):
        new_dir = QFileDialog.getExistingDirectory(self, "Select auto-save directory", self.save_dir)
        if new_dir:
            self.save_dir = new_dir; os.makedirs(self.save_dir, exist_ok=True)
            self.lbl_dir.setText(self.save_dir)

    def load_avg_file(self):
        fn, _ = QFileDialog.getOpenFileName(self, "選擇 .asc 平均檔", "", "ASC Files (*.asc)")
        if not fn: return
        ev, x_avg, y_avg = self._read_avg_asc(fn)
        self.ax_avg.clear()
        self.ax_avg.plot(ev, x_avg, "--b", label="X/EDC")
        self.ax_avg.plot(ev, y_avg, "--r", label="Y/EDC")
        self.ax_avg.set_xlabel("Energy (eV)")
        self.ax_avg.set_ylabel("ΔR/R")
        self.ax_avg.legend(); self.ax_avg.grid(True)
        self.ax_avg.relim()           # 重新計算資料界限
        self.ax_avg.autoscale_view()  # 依界限自動縮放
        self.canvas_avg.draw_idle()

    @staticmethod
    def _read_avg_asc(fn):
        ev=[]; x=[]; y=[]; mode=0
        with open(fn, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln: continue
                if ln.startswith("energy") and "X" in ln: mode=1; continue
                if ln.startswith("energy") and "Y" in ln: mode=2; continue
                e,v = map(float, ln.split())
                if mode==1: ev.append(e); x.append(v)
                elif mode==2: y.append(v)
        return np.asarray(ev), np.asarray(x), np.asarray(y)
  
    @QtCore.pyqtSlot(str)
    def show_error_dialog(self, msg: str):
        QtWidgets.QMessageBox.critical(self, "Lock-in Error", msg)

class GotoWorker(QtCore.QObject):
    finished = QtCore.pyqtSignal()
    error    = QtCore.pyqtSignal(str)

    def __init__(self, motor, target_idx: int):
        super().__init__()
        self.motor = motor
        self.target_idx = int(target_idx)
        self._stop = False

    @QtCore.pyqtSlot()
    def run(self):
        try:
            # 單一指令到位（會在這個背景執行緒阻塞等 OK）
            self.motor.goto(self.target_idx)
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self.finished.emit()
