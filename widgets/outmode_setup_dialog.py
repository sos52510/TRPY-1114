# widgets/outmode_setup_dialog.py
from __future__ import annotations
from PyQt5 import QtCore, QtWidgets
from drivers.temp import TempControllerBase, LakeShore335, LakeShore336

class OutmodeSetupDialog(QtWidgets.QDialog):
    """
    以選單設定 OUTMODE（Lake Shore 335/336）：
      OUTMODE <output>,<mode>,<input>,<powerup>
    僅在按下「套用」時才會送指令；按右上角關閉或取消不送。
    """
    def __init__(self, ctrl: TempControllerBase | None, parent=None):
        super().__init__(parent)
        self.ctrl = ctrl
        self.setWindowTitle("Output mode (OUTMODE)")
        self.setModal(True)

        v = QtWidgets.QVBoxLayout(self)

        form = QtWidgets.QFormLayout()
        # Output
        self.cmb_out = QtWidgets.QComboBox()
        self.cmb_out.addItems(["1：Output 1", "2：Output 2"])
        form.addRow("輸出通道", self.cmb_out)

        # Mode（以文字說明，內部對應碼）
        self.cmb_mode = QtWidgets.QComboBox()
        # 常用三種：0=Off, 1=Closed loop PID, 3=Open loop
        self._mode_map = {
            "關閉（Off）": 0,
            "閉迴路 PID（Closed loop）": 1,
            "開迴路（Open loop）": 3,
        }
        self.cmb_mode.addItems(list(self._mode_map.keys()))
        form.addRow("控制模式", self.cmb_mode)

        # Input（A/B）
        self.cmb_inp = QtWidgets.QComboBox()
        # 335/336：1=A, 2=B（常見）
        self._inp_map = {
            "感測器 A": 1,
            "感測器 B": 2,
        }
        self.cmb_inp.addItems(list(self._inp_map.keys()))
        form.addRow("控制輸入", self.cmb_inp)

        # Power-up enable
        self.cmb_pwr = QtWidgets.QComboBox()
        self._pwr_map = {
            "上電不自動啟用（建議）": 0,
            "上電自動啟用": 1,
        }
        self.cmb_pwr.addItems(list(self._pwr_map.keys()))
        form.addRow("上電行為", self.cmb_pwr)

        v.addLayout(form)

        # Buttons
        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        v.addWidget(btns)

        # 可用性：只有 335/336 開放
        ok_model = isinstance(self.ctrl, (LakeShore335, LakeShore336))
        for w in (self.cmb_out, self.cmb_mode, self.cmb_inp, self.cmb_pwr, btns):
            w.setEnabled(ok_model)
        if not ok_model:
            tip = QtWidgets.QLabel("目前僅 Lake Shore 335/336 支援 OUTMODE 設定。")
            tip.setStyleSheet("color:#a00;")
            v.insertWidget(0, tip)

        # Signals
        btns.accepted.connect(self._on_apply)
        btns.rejected.connect(self.reject)

    @QtCore.pyqtSlot()
    def _on_apply(self):
        if not isinstance(self.ctrl, (LakeShore335, LakeShore336)):
            QtWidgets.QMessageBox.warning(self, "OUTMODE", "目前僅 335/336 支援 OUTMODE 設定。")
            return
        try:
            out = 1 if self.cmb_out.currentIndex() == 0 else 2
            mode_code = self._mode_map[self.cmb_mode.currentText()]
            inp_code  = self._inp_map[self.cmb_inp.currentText()]
            pwr_code  = self._pwr_map[self.cmb_pwr.currentText()]
            # 直接透過 driver 方法送出
            self.ctrl.apply_outmode(out, mode_code, inp_code, pwr_code)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "套用失敗", str(e))
            return
        self.accept()
