from PyQt5 import QtCore, QtWidgets
from workers import MotorMoveWorker

# --- NEW: Axis Settings Dialog（Grating 專用）---
class _GratingAxisSettings(QtWidgets.QDialog):
    def __init__(self, motor, parent=None):
        super().__init__(parent)
        self.settings = QtCore.QSettings("TRLab","ThermoreflectanceGUI")
        self.setWindowTitle("Grating Axis Settings")
        self.motor = motor

        v = QtWidgets.QFormLayout(self)

        # Speed
        self.spn_ms = QtWidgets.QDoubleSpinBox()
        self.spn_ms.setRange(0.08, 20.0)
        self.spn_ms.setSingleStep(0.01)
        self.spn_ms.setValue(8.0)
        v.addRow("Period per step (ms)", self.spn_ms)

        # DATA1：deg/step
        self.cmb_data1 = QtWidgets.QComboBox()
        self.cmb_data1.addItems(["0 → 0.72°/step", "1 → 0.36°/step",
                                 "2 → 0.18°/step", "3 → 0.09°/step", "Custom…"])
        v.addRow("DATA1 (deg/step)", self.cmb_data1)

        self.spn_deg = QtWidgets.QDoubleSpinBox()
        self.spn_deg.setRange(0.01, 10.0); self.spn_deg.setDecimals(3)
        self.spn_deg.setSingleStep(0.01);  self.spn_deg.setValue(0.36)
        self.spn_deg.setEnabled(False)
        v.addRow("Custom deg/step", self.spn_deg)

        # Counter per revolution
        self.spn_crev = QtWidgets.QSpinBox()
        self.spn_crev.setRange(10, 100000); self.spn_crev.setValue(100)
        v.addRow("Counter grids per rev", self.spn_crev)

        # Grating
        self.cmb_grat = QtWidgets.QComboBox(); self.cmb_grat.addItems(["1200 lines", "600 lines"])
        v.addRow("Grating", self.cmb_grat)

        # Derived（唯讀）
        self.lbl_ppi = QtWidgets.QLabel("—")
        self.lbl_ppn = QtWidgets.QLabel("—")
        self.lbl_npi = QtWidgets.QLabel("—")
        v.addRow("Pulses / idx", self.lbl_ppi)
        v.addRow("Pulses / nm (theory)", self.lbl_ppn)
        v.addRow("nm / idx (theory)", self.lbl_npi)

        # Buttons
        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        v.addRow(box)

        # 讀 QSettings 初值
        ms  = float(self.settings.value("Grating/period_ms", 8.0))
        idx = int(self.settings.value("Grating/data1_index", 1))
        deg = float(self.settings.value("Grating/deg_step_custom", 0.36))
        crev= int(self.settings.value("Grating/c_rev", 100))
        grat= int(self.settings.value("Grating/grating_idx", 0))
        self.spn_ms.setValue(ms)
        self.cmb_data1.setCurrentIndex(idx if 0 <= idx <= 4 else 1)
        self.spn_deg.setValue(deg); self.spn_deg.setEnabled(self.cmb_data1.currentIndex()==4)
        self.spn_crev.setValue(crev); self.cmb_grat.setCurrentIndex(grat)

        # events
        def _on_data1(i):
            if i == 4: # Custom
                self.spn_deg.setEnabled(True)
            else:
                self.spn_deg.setEnabled(False)
                self.spn_deg.setValue([0.72,0.36,0.18,0.09][i])
            _upd()
        self.cmb_data1.currentIndexChanged.connect(_on_data1)

        def _upd():
            deg = self.spn_deg.value()
            crev = self.spn_crev.value()
            steps_per_rev = 360.0 / deg
            pulses_per_idx = steps_per_rev / crev
            nm_rev = 100.0 if self.cmb_grat.currentIndex()==0 else 200.0
            pulses_per_nm = steps_per_rev / nm_rev
            nm_per_idx = nm_rev / crev
            self.lbl_ppi.setText(f"{pulses_per_idx:.3f}")
            self.lbl_ppn.setText(f"{pulses_per_nm:.3f}")
            self.lbl_npi.setText(f"{nm_per_idx:.3f}")
        self.spn_deg.valueChanged.connect(_upd)
        self.spn_crev.valueChanged.connect(_upd)
        self.cmb_grat.currentIndexChanged.connect(_upd)
        self.spn_ms.valueChanged.connect(lambda _:_upd())
        _upd()

        box.accepted.connect(self.accept); box.rejected.connect(self.reject)

    def apply(self):
        # 寫回 motor（不改名稱，不生新 JOG）
        ms = self.spn_ms.value()
        self.motor.set_period_ms('G', ms)

        deg = self.spn_deg.value()
        crev = self.spn_crev.value()
        self.motor.set_counter_params(deg, crev)

        nm_rev = 100.0 if self.cmb_grat.currentIndex()==0 else 200.0
        self.motor.set_grating_nm_per_rev(nm_rev)

        self.settings.setValue("Grating/period_ms", float(self.spn_ms.value()))
        self.settings.setValue("Grating/data1_index", int(self.cmb_data1.currentIndex()))
        self.settings.setValue("Grating/deg_step_custom", float(self.spn_deg.value()))
        self.settings.setValue("Grating/c_rev", int(self.spn_crev.value()))
        self.settings.setValue("Grating/grating_idx", int(self.cmb_grat.currentIndex()))

        # 通知父元件刷新「最小步距」灰字（若父元件實作了）
        parent = self.parent()
        try:
            cb = getattr(parent, "_update_res_hint", None)
            if callable(cb):
                cb()
            else:
                # 後備：若使用了 MinStepHint 幫手物件
                rh = getattr(parent, "_res_hint", None)
                if rh and hasattr(rh, "update"):
                    rh.update()
        except Exception:
            pass

class CalibrationWidget(QtWidgets.QWidget):
    """手動建立 / 載入校正表；支援 jog 微移馬達。"""
    cal_loaded = QtCore.pyqtSignal(list)          # [(nm, phys_idx), …]
    
    def __init__(self, motor, mapper, parent=None):
        super().__init__(parent)
        self.motor = motor
        self.mapper = mapper
        self.cal_tbl = []                         # 暫存校正點
        self._idx_known = False

        # ───── 控件 ─────
        self.spn_nm   = QtWidgets.QDoubleSpinBox(); self.spn_nm.setRange(100,3000); self.spn_nm.setDecimals(1); self.spn_nm.setSingleStep(0.1)
        self.spn_idx_now  = QtWidgets.QSpinBox()
        self.spn_idx_now.setRange(99, 999)              # -1 當作「尚未設定」
        self.spn_idx_now.setSpecialValueText("— Not configured —")
        self.spn_idx_now.setValue(99)                   # 預設顯示「— 未設定 —」
        self.spn_step = QtWidgets.QDoubleSpinBox(); self.spn_step.setRange(0.1,200); self.spn_step.setDecimals(1); self.spn_step.setValue(1.0)
        self.btn_ccw  = QtWidgets.QPushButton("↺")
        self.btn_cw   = QtWidgets.QPushButton("↻")
        self.btn_add  = QtWidgets.QPushButton("Add calibration point")
        self.tbl_calib  = QtWidgets.QListWidget()
        self.btn_save = QtWidgets.QPushButton("Save as CSV")
        self.btn_load = QtWidgets.QPushButton("Load calibration file…")
        self.btn_settings = QtWidgets.QPushButton("Grating Axis Settings")  # NEW
        self.lbl_res = QtWidgets.QLabel("Min step @ current = — nm")        # NEW（純提示）

        self.tbl_calib = QtWidgets.QTableWidget(); self.tbl_calib.setColumnCount(2)
        self.tbl_calib.setHorizontalHeaderLabels(["idx", "nm"])
        self.lbl_status = QtWidgets.QLabel("— Not loaded —")

        # ───── 版面 ─────
        g = QtWidgets.QGridLayout(self)
        g.setContentsMargins(4,4,4,4);  g.setVerticalSpacing(2)
        g.addWidget(QtWidgets.QLabel("Spectrometer wavelength (nm)"), 0,0); g.addWidget(self.spn_nm, 0,1)
        g.addWidget(QtWidgets.QLabel("Counter position"),       0,2); g.addWidget(self.spn_idx_now,0,3)
        g.addWidget(QtWidgets.QLabel("Step size (nm)"),      1,0); g.addWidget(self.spn_step,1,1)
        g.addWidget(self.btn_ccw, 1,2); g.addWidget(self.btn_cw, 1,3)
        g.addWidget(self.lbl_res,                                      2,1,1,1, alignment=QtCore.Qt.AlignLeft)  # NEW
        g.addWidget(self.btn_settings,                                 1,4)                                      # NEW
        g.addWidget(self.btn_add, 0,4)
        g.addWidget(self.tbl_calib, 2,0,1,5)
        g.addWidget(self.btn_save,3,3); g.addWidget(self.btn_load,3,4)
    
        g.addWidget(self.lbl_status, 3, 0, 1, 2)

        # ───── 事件 ─────
        self.btn_settings.clicked.connect(self._open_settings)   # NEW
        self.btn_ccw.clicked.connect(lambda: self.jog(-1))
        self.btn_cw .clicked.connect(lambda: self.jog(+1))
        self.btn_add.clicked.connect(self.add_point)
        self.btn_save.clicked.connect(self.on_save_calib)
        self.btn_load.clicked.connect(self.load_calibration)
        self.motor.positionChanged.connect(self._on_motor_pos)
        self.motor.hitLimit.connect(self._on_limit)
        self.spn_idx_now.editingFinished.connect(self._on_idx_edit)

    # NEW
    def _open_settings(self):
        dlg = _GratingAxisSettings(self.motor, self)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            dlg.apply()
            # 依 grating 選擇切換校正檔
            import pathlib
            idx = dlg.cmb_grat.currentIndex()   # 0:1200, 1:600
            csv = pathlib.Path(f"calibration_{'1200' if idx==0 else '600'}.csv")
            self.mapper.load(csv)               # Mapper 會自動處理空檔/點數不足的狀態
            self.lbl_status.setText(f"Loaded: {csv.name}" if self.mapper.loaded else "— Not loaded —")
            self._update_res_hint()

    # NEW：只提示，不限制
    def _update_res_hint(self):
        # 以理論『nm/idx』或校正局部 Δλ_min 略估
        try:
            nm = float(self.spn_nm.value())
            # 有校正 → 取鄰近 idx 的 nm 差
            if self.mapper.point_count() >= 2:
                idx_f = float(self.mapper.idx_from_nm(nm))
                i0 = int(max(min(idx_f, 998), 0))
                nm0 = float(self.mapper.nm_from_idx(i0))
                nm1 = float(self.mapper.nm_from_idx(i0+1))
                dl_min = abs(nm1 - nm0)
            else:
                dl_min = self.motor.nm_per_idx()
        except Exception:
            dl_min = self.motor.nm_per_idx()

        step = float(self.spn_step.value())
        color = "#888"
        if step < 1.0 * dl_min: color = "#d00"
        elif step < 1.5 * dl_min: color = "#d70"
        self.lbl_res.setText(f"Min step ≈ {dl_min:.3f} nm")
        self.lbl_res.setStyleSheet(f"color:{color}; font-size:10px;")
        
    def _on_motor_pos(self, val: int) -> None:
        self._idx_known = True
        self.spn_idx_now.setValue(val)

    def _on_idx_edit(self) -> None:
        self._idx_known = True
        self.motor.position = self.spn_idx_now.value()

    def _on_limit(self, idx: int) -> None:
        QtWidgets.QMessageBox.warning(self, "Limit reached", f"Position {idx} exceeds the safe range")

    # ───── 功能（修改 JOG：永遠理論） ─────
    # 取代原本的 _nm_to_pulse()
    def _nm_to_idx(self, nm_val: float) -> int:
        # 理論：每 1 idx 有多少 nm（跟 grating 與計數器有關）
        nm_per_idx = max(self.motor.nm_per_idx(), 1e-12)
        return int(round(abs(nm_val) / nm_per_idx))

    def jog(self, sign: int):
        if hasattr(self, "worker") and self.worker.isRunning():
            return
        if not self._idx_known:
            QtWidgets.QMessageBox.warning(self, "Unknown counter", "Please enter the current counter position first！")
            return

        step_nm   = float(self.spn_step.value())
        delta_idx = self._nm_to_idx(step_nm)     # ← 改成 idx
        target_idx = self.motor.position + sign * delta_idx
        self.worker = MotorMoveWorker(self.motor, int(target_idx), self)
        self.worker.finished.connect(self._on_motor_pos)
        self.worker.start()

    def add_point(self):
        lam_nm = self.spn_nm.value()
        pulse  = self.spn_idx_now.value()

        if not self._idx_known:
            QtWidgets.QMessageBox.warning(self, "Unknown counter", "Please enter the current counter position first！")
            return

        # ① 寫入 Mapper
        self.mapper.add_point(idx=pulse, nm=lam_nm)

        # ② 本地暫存
        self.cal_tbl.append((lam_nm, pulse))

        # ③ 更新 GUI（QTableWidget 版本）
        row = self.tbl_calib.rowCount()
        self.tbl_calib.insertRow(row)

        self.tbl_calib.setItem(row, 0, QtWidgets.QTableWidgetItem(str(pulse)))
        self.tbl_calib.setItem(row, 1, QtWidgets.QTableWidgetItem(f"{lam_nm:.1f}"))

        # ④ 發 signal 讓 ExperimentWidget 重建校正表
        self.cal_loaded.emit(list(zip(self.mapper.nm_arr, self.mapper.idx_arr)))
    
    def on_save_calib(self):
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save calibration file", "", "CSV (*.csv);;All Files (*)"
        )
        if filename:
            try:
                self.mapper.save(filename)
                QtWidgets.QMessageBox.information(self, "Done", f"Successfully written to {filename}")
            except Exception as e:
                QtWidgets.QMessageBox.critical(self, "Save operation failed", str(e))

    def load_calibration(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Load calibration CSV", "", "CSV (*.csv)")

        if not path:          # 使用者按取消
            return

        try:
            # 1) 交給 Mapper 讀檔（假設回傳 idx 與 nm 陣列）
            self.mapper.load(path)
            idx_arr = self.mapper.idx_arr       # 直接取陣列
            nm_arr  = self.mapper.nm_arr       
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "Load operation failed", str(e))
            return

        # 2) **把資料灌進表格**
        self.tbl_calib.setRowCount(len(idx_arr))
        for row, (idx, nm) in enumerate(zip(idx_arr, nm_arr)):
            self.tbl_calib.setItem(row, 0, QtWidgets.QTableWidgetItem(str(idx)))
            self.tbl_calib.setItem(row, 1, QtWidgets.QTableWidgetItem(f"{nm:.2f}"))

        # 3) **把狀態 flag 打開，供 ExperimentWidget 檢查**
        self.mapper.loaded = True              # ← 你原本的屬性名可能叫 ready/valid
        self.lbl_status.setText("✔ Successfully loaded")  # （可選）把提示文字換成打勾

        self.cal_loaded.emit(list(zip(self.mapper.nm_arr, self.mapper.idx_arr)))
