from __future__ import annotations
from PyQt5 import QtCore, QtWidgets
import time


class _NDFAxisSettings(QtWidgets.QDialog):
    def __init__(self, motor, settings: QtCore.QSettings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("NDF Axis Settings")
        self.motor    = motor
        self.settings = settings

        form = QtWidgets.QFormLayout(self)

        self.spn_ms = QtWidgets.QDoubleSpinBox()
        self.spn_ms.setRange(0.08, 1000.0); self.spn_ms.setDecimals(2)

        self.cmb_data1 = QtWidgets.QComboBox()
        self.cmb_data1.addItems(["0 → 0.72°/step","1 → 0.36°/step","2 → 0.18°/step","3 → 0.09°/step","Custom…"])

        self.spn_deg = QtWidgets.QDoubleSpinBox()
        self.spn_deg.setRange(0.01,10.0); self.spn_deg.setDecimals(3); self.spn_deg.setSingleStep(0.01)

        # 讀 QSettings 初值
        try:
            ms  = float(self.settings.value("NDF/period_ms", 8.00))
            idx = int(self.settings.value("NDF/data1_index", 1))
            deg = float(self.settings.value("NDF/deg_step_custom", 0.36))
        except Exception:
            ms, idx, deg = 8.00, 1, 0.36
        self.spn_ms.setValue(ms)
        self.cmb_data1.setCurrentIndex(idx if 0 <= idx <= 4 else 1)
        self.spn_deg.setValue(deg)
        self.spn_deg.setEnabled(self.cmb_data1.currentIndex()==4)

        form.addRow("Period per step (ms)", self.spn_ms)
        form.addRow("DATA1 (deg/step)", self.cmb_data1)
        form.addRow("Custom deg/step", self.spn_deg)

        def _on_d1(i):
            self.spn_deg.setEnabled(i==4)
            if i<4:
                self.spn_deg.setValue([0.72,0.36,0.18,0.09][i])
        self.cmb_data1.currentIndexChanged.connect(_on_d1)

        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(box)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)

    def apply(self):
        ms  = float(self.spn_ms.value())
        idx = int(self.cmb_data1.currentIndex())
        deg = [0.72,0.36,0.18,0.09][idx] if idx<4 else float(self.spn_deg.value())

        # 寫馬達
        if hasattr(self.motor, "set_period_ms"): self.motor.set_period_ms('N', ms)
        if hasattr(self.motor, "set_data1_deg_step"): self.motor.set_data1_deg_step('N', deg)
        else: setattr(self.motor, "_deg_per_step", deg)  # 後備

        # 存設定
        self.settings.setValue("NDF/period_ms", ms)
        self.settings.setValue("NDF/data1_index", idx)
        self.settings.setValue("NDF/deg_step_custom", float(self.spn_deg.value()))


class NDFWidget(QtWidgets.QGroupBox):
    edcUpdated = QtCore.pyqtSignal(float)  # 外部可灌即時 EDC

    def __init__(self, motor, parent=None):
        super().__init__(parent)
        self.setTitle("NDF 控制")
        self.motor    = motor
        self._live_edc = 0.0

        # ---- serial/send_raw 相容 ----
        self._ser    = getattr(motor, "_ser", getattr(motor, "ser", None))
        self._has_sr = hasattr(motor, "send_raw")
        self._write  = (getattr(motor, "_write_line", None) or getattr(motor, "_write", None))
        self._waitok = (getattr(motor, "_send_and_wait_ok", None) or
                        getattr(motor, "_wait_ack_ok", None) or
                        getattr(motor, "_wait_ok", None))

        self.settings = QtCore.QSettings("TRLab","ThermoreflectanceGUI")

        v = QtWidgets.QVBoxLayout(self)

        # ---- Jog 區 ----
        form = QtWidgets.QFormLayout()
        self.spn_step = QtWidgets.QSpinBox()
        self.spn_step.setRange(1, 1_000_000); self.spn_step.setValue(100)
        form.addRow("Jog step", self.spn_step)

        row = QtWidgets.QHBoxLayout()
        self.btn_jm = QtWidgets.QPushButton("Jog − (NJG{step})")
        self.btn_jp = QtWidgets.QPushButton("Jog + (NJG{step})")
        row.addWidget(self.btn_jm); row.addWidget(self.btn_jp); row.addStretch(1)
        wrap = QtWidgets.QWidget(); wrap.setLayout(row)
        form.addRow("", wrap)
        v.addLayout(form)

        # ---- Axis Settings ----
        self.btn_axis_settings = QtWidgets.QPushButton("Axis Settings…")
        self.btn_axis_settings.clicked.connect(self._open_axis_settings)
        v.addWidget(self.btn_axis_settings, 0, QtCore.Qt.AlignLeft)

        # ---- Auto-Lock 區 ----
        grp = QtWidgets.QGroupBox("Auto-Lock (EDC)")
        g = QtWidgets.QGridLayout(grp)

        self.spn_set  = QtWidgets.QDoubleSpinBox(); self.spn_set.setRange(-1e9,1e9); self.spn_set.setDecimals(3); self.spn_set.setValue(1.000)
        self.spn_tol  = QtWidgets.QDoubleSpinBox(); self.spn_tol.setRange(0.0,100.0); self.spn_tol.setDecimals(2); self.spn_tol.setValue(2.0)
        self.spn_coa  = QtWidgets.QSpinBox();       self.spn_coa.setRange(1,100000);  self.spn_coa.setValue(50)
        self.spn_fin  = QtWidgets.QSpinBox();       self.spn_fin.setRange(1,100000);  self.spn_fin.setValue(5)
        self.spn_poll = QtWidgets.QSpinBox();       self.spn_poll.setRange(50,2000);  self.spn_poll.setValue(150)

        self.chk_run_scan = QtWidgets.QCheckBox("Run during scan")
        self.chk_run_scan.setChecked(bool(int(self.settings.value("NDF/run_during_scan", 0))))  # 預設關
        self.chk_run_scan.toggled.connect(lambda v: self.settings.setValue("NDF/run_during_scan", int(v)))

        self.lbl_pos  = QtWidgets.QLabel("Position: —")
        self.lbl_edc  = QtWidgets.QLabel("EDC: —")
        self.lbl_err  = QtWidgets.QLabel("Err: —")
        self.lbl_stat = QtWidgets.QLabel("Status: —")

        g.addWidget(QtWidgets.QLabel("Setpoint"),0,0);        g.addWidget(self.spn_set,0,1)
        g.addWidget(QtWidgets.QLabel("Tolerance (%)"),0,2);   g.addWidget(self.spn_tol,0,3)
        g.addWidget(QtWidgets.QLabel("Coarse steps"),1,0);    g.addWidget(self.spn_coa,1,1)
        g.addWidget(QtWidgets.QLabel("Fine steps"),1,2);      g.addWidget(self.spn_fin,1,3)
        g.addWidget(QtWidgets.QLabel("Poll (ms)"),2,0);       g.addWidget(self.spn_poll,2,1)
        g.addWidget(self.chk_run_scan,2,2,1,2)

        g.addWidget(self.lbl_pos,3,0,1,2); g.addWidget(self.lbl_edc,3,2,1,2)
        g.addWidget(self.lbl_err,4,0,1,2); g.addWidget(self.lbl_stat,4,2,1,2)

        v.addWidget(grp)
        v.addStretch(1)

        # 綁定
        self.btn_jp.clicked.connect(self._on_jp)
        self.btn_jm.clicked.connect(self._on_jm)
        self.edcUpdated.connect(self._on_edc)

    # --------- handlers / internals ---------

    def _open_axis_settings(self):
        dlg = _NDFAxisSettings(self.motor, self.settings, self)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            dlg.apply()

    def _on_edc(self, v: float):
        self._live_edc = float(v)
        try:
            self.lbl_edc.setText(f"EDC: {self._live_edc:.6g}")
        except Exception:
            pass

    def _on_jp(self):
        step = int(self.spn_step.value())
        self._send_raw(f"NJG{step}", expect_reply=True)
        self._refresh_pos()

    def _on_jm(self):
        step = int(self.spn_step.value())
        self._send_raw(f"NJG{-step}", expect_reply=True)
        self._refresh_pos()

    def _on_qpos(self):
        self._refresh_pos(force=True)

    # ---- I/O helpers ----

    def _refresh_pos(self, force: bool = False):
        resp = self._send_raw("NQPOS?", expect_reply=True)
        ok = (resp and (resp.lstrip("+-").isdigit()))
        self.lbl_pos.setText(f"Position: {resp if ok else '—'}")

    def _send_raw(self, cmd: str, expect_reply: bool = True, timeout: float = 8.0) -> str:
        cmd = (cmd or "").strip()
        if not cmd:
            return ""
        # 優先 motor.send_raw（新版/舊版簽名）
        if self._has_sr:
            try:
                r = self.motor.send_raw(cmd, expect_reply=expect_reply, timeout=timeout)
            except TypeError:
                r = self.motor.send_raw(cmd)
            except Exception:
                return ""
            return r or ""

        # 次選：_write + _waitok
        is_move = cmd.startswith(("N", "NJG", "NS", "NX")) and not cmd.endswith("?")
        if is_move and self._write and self._waitok:
            try:
                self._write(cmd)
                self._waitok(max(timeout, 1.0))
                return "OK"
            except Exception:
                return ""

        # 最後：直接 serial（CRLF）
        if not self._ser:
            return ""
        try:
            self._ser.reset_input_buffer()
        except Exception:
            pass
        try:
            self._ser.write((cmd + "\r\n").encode("ascii", "ignore"))
            if not expect_reply:
                return ""
            if is_move:
                deadline = time.time() + timeout
                while time.time() < deadline:
                    if self._ser.in_waiting:
                        txt = self._ser.readline().decode("ascii","ignore").strip()
                        if "OK" in txt:  return "OK"
                        if "ERR" in txt: return txt
                    time.sleep(0.01)
                return ""
            else:
                return self._ser.readline().decode("ascii","ignore").strip()
        except Exception:
            return ""
