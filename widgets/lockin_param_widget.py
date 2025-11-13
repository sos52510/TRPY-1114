from drivers.lockin import LockInNF5610B, LockInBase, LockInDummy
import time
from PyQt5 import QtWidgets, QtCore


class LockInParamWidget(QtWidgets.QGroupBox):
    reconnectRequested = QtCore.pyqtSignal(str, str)  # model, resource

    def __init__(self, lockin, parent=None):
        super().__init__(parent)
        self.lockin = lockin
        self.model = "Dummy"
        self.resource = ""
        self._amp_last = 0.0

        v = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget()
        v.addWidget(self.tabs)

        # ---------- NF 5610B ----------
        self.pg_nf = QtWidgets.QWidget(); nf = QtWidgets.QFormLayout(self.pg_nf)

        # Resource + Reconnect
        self.ed_nf_res = QtWidgets.QLineEdit("GPIB0::2::INSTR")
        self.btn_nf_re = QtWidgets.QPushButton("重新連線")
        row = QtWidgets.QHBoxLayout(); row.addWidget(self.ed_nf_res); row.addWidget(self.btn_nf_re)
        wrap = QtWidgets.QWidget(); wrap.setLayout(row)
        nf.addRow("Resource", wrap)

        # ★ 其餘控件通通放進 body 容器裡 ★
        self.nf_body = QtWidgets.QWidget()
        nf_body_form = QtWidgets.QFormLayout(self.nf_body)

        # Reference
        self.cmb_brm = QtWidgets.QComboBox()
        self.cmb_brm.addItems(["0: INT F", "1: INT 2F", "2: EXT F", "3: EXT 2F"])
        self.cmb_brm.setCurrentIndex(0)
        nf_body_form.addRow("Reference (BRM)", self.cmb_brm)

        # Filter: BFR / FMO / FRQ(count,range) + arrow
        self.cmb_bfr = QtWidgets.QComboBox()
        self.cmb_bfr.addItems(["0: 0.5–12 Hz", "1: 10–120 Hz", "2: 100–1.2 kHz", "3: 1–12 kHz", "4: 10–200 kHz"])
        self.cmb_bfr.setCurrentIndex(0)

        self.cmb_fmo = QtWidgets.QComboBox()
        self.cmb_fmo.addItems([
            "0: THRU","1: HPF","2: LPF",
            "30: Normal Q1","31: Normal Q5","32: Normal Q30",
            "33: LPF Type Q1","34: LPF Type Q5","35: LPF Type Q30",
            "36: LPF Type","37: LPF Type Q?","38: LPF Type Q30"
        ])
        self.cmb_fmo.setCurrentIndex(5)  # UI上預設先指到 LPF，再在預設值階段設32

        frq_row = QtWidgets.QHBoxLayout()
        self.spn_frq_cnt = QtWidgets.QSpinBox(); self.spn_frq_cnt.setRange(0, 1200); self.spn_frq_cnt.setValue(40)
        self.cmb_frq_rng = QtWidgets.QComboBox(); self.cmb_frq_rng.addItems(["1","2","3","4"]); self.cmb_frq_rng.setCurrentIndex(0)
        self.lbl_frq_tip = QtWidgets.QLabel("→ 4.0 Hz")
        frq_row.addWidget(QtWidgets.QLabel("count")); frq_row.addWidget(self.spn_frq_cnt)
        frq_row.addWidget(QtWidgets.QLabel("range")); frq_row.addWidget(self.cmb_frq_rng); frq_row.addWidget(self.lbl_frq_tip)
        frq_wrap = QtWidgets.QWidget(); frq_wrap.setLayout(frq_row)

        nf_body_form.addRow("BFR (F RANGE)", self.cmb_bfr)
        nf_body_form.addRow("FMO (Filter mode)", self.cmb_fmo)
        nf_body_form.addRow("FFQ (cutoff)", frq_wrap)

        # Time constant + Sensitivity（在 BTC 下方）
        self.cmb_btc = QtWidgets.QComboBox()
        for i, t in enumerate(["1 ms","3 ms","10 ms","30 ms","100 ms","300 ms","1 s","3 s","10 s","30 s"]):
            self.cmb_btc.addItem(f"{i}: {t}")
        self.cmb_btc.setCurrentIndex(6)

        self.cmb_bss = QtWidgets.QComboBox()
        bss_table = [(-2,"100 nV"),(-1,"300 nV"),(0,"1 µV"),(1,"3 µV"),(2,"10 µV"),(3,"30 µV"),
                     (4,"100 µV"),(5,"300 µV"),(6,"1 mV"),(7,"3 mV"),(8,"10 mV"),
                     (9,"30 mV"),(10,"100 mV"),(11,"300 mV"),(12,"1 V")]
        for idx, txt in bss_table:
            self.cmb_bss.addItem(f"{idx}: {txt}", userData=idx)
        self.cmb_bss.setCurrentIndex(10)  # 6:1mV 的顯示列索引是 8，但不影響 setData

        nf_body_form.addRow("BTC (Time constant)", self.cmb_btc)
        nf_body_form.addRow("Sensitivity (BSS)", self.cmb_bss)

        # Internal OSC：OFQ(count,range) + OLV(count,range) + Arrows + Ramp
        ofq_row = QtWidgets.QHBoxLayout()
        self.spn_ofq_cnt = QtWidgets.QSpinBox(); self.spn_ofq_cnt.setRange(0,1200); self.spn_ofq_cnt.setValue(40)
        self.cmb_ofq_rng = QtWidgets.QComboBox(); self.cmb_ofq_rng.addItems(["1","2","3","4"]); self.cmb_ofq_rng.setCurrentIndex(0)
        self.lbl_ofq_tip = QtWidgets.QLabel("→ 4.0 Hz")
        ofq_row.addWidget(QtWidgets.QLabel("count")); ofq_row.addWidget(self.spn_ofq_cnt)
        ofq_row.addWidget(QtWidgets.QLabel("range")); ofq_row.addWidget(self.cmb_ofq_rng); ofq_row.addWidget(self.lbl_ofq_tip)
        ofq_wrap = QtWidgets.QWidget(); ofq_wrap.setLayout(ofq_row)

        olv_row = QtWidgets.QHBoxLayout()
        self.spn_olv_cnt = QtWidgets.QSpinBox(); self.spn_olv_cnt.setRange(0,255); self.spn_olv_cnt.setValue(0)
        self.cmb_olv_rng = QtWidgets.QComboBox(); self.cmb_olv_rng.addItems(["0","1","2"]); self.cmb_olv_rng.setCurrentIndex(2)
        self.lbl_olv_tip = QtWidgets.QLabel("→ 0.000 V")
        olv_row.addWidget(QtWidgets.QLabel("count")); olv_row.addWidget(self.spn_olv_cnt)
        olv_row.addWidget(QtWidgets.QLabel("range")); olv_row.addWidget(self.cmb_olv_rng); olv_row.addWidget(self.lbl_olv_tip)
        olv_wrap = QtWidgets.QWidget(); olv_wrap.setLayout(olv_row)

        nf_body_form.addRow("OFQ (internal F)", ofq_wrap)
        nf_body_form.addRow("OLV (internal level)", olv_wrap)

        # Ramp
        self.chk_ramp_nf = QtWidgets.QCheckBox("Ramp amplitude (1 s/step)")
        self.chk_ramp_nf.setChecked(True)
        self.spn_steps_nf = QtWidgets.QSpinBox(); self.spn_steps_nf.setRange(3,10); self.spn_steps_nf.setValue(5)
        ramp_row = QtWidgets.QHBoxLayout(); ramp_row.addWidget(self.chk_ramp_nf); ramp_row.addWidget(QtWidgets.QLabel("Steps")); ramp_row.addWidget(self.spn_steps_nf)
        ramp_wrap = QtWidgets.QWidget(); ramp_wrap.setLayout(ramp_row)
        nf_body_form.addRow(ramp_wrap)

        # Average
        self.cmb_avm = QtWidgets.QComboBox(); self.cmb_avm.addItems(["0: None","1: LIN","2: EXP"]); self.cmb_avm.setCurrentIndex(0)
        self.spn_avt = QtWidgets.QSpinBox(); self.spn_avt.setRange(0,9); self.spn_avt.setValue(0); self.spn_avt.setEnabled(False)
        avg_row = QtWidgets.QHBoxLayout(); avg_row.addWidget(self.cmb_avm); avg_row.addWidget(QtWidgets.QLabel("AVT (2^n)")); avg_row.addWidget(self.spn_avt)
        avg_wrap = QtWidgets.QWidget(); avg_wrap.setLayout(avg_row)
        nf_body_form.addRow("Average", avg_wrap)

        # Utility：Auto Tune 獨立開關
        self.chk_aut = QtWidgets.QCheckBox("Auto Tune")
        nf_body_form.addRow(self.chk_aut)
        self.btn_apply_nf = QtWidgets.QPushButton("套用（5610B）")
        nf_body_form.addRow(self.btn_apply_nf)
        nf.addRow(self.nf_body)
        self.tabs.addTab(self.pg_nf, "NF 5610B")

        # ---------- SR 7265 ----------
        # ---- 7265 頁 ----
        self.pg_sr = QtWidgets.QWidget(); sr = QtWidgets.QFormLayout(self.pg_sr)
        self.ed_sr_res = QtWidgets.QLineEdit("GPIB0::23::INSTR")
        self.btn_sr_re = QtWidgets.QPushButton("重新連線")
        row = QtWidgets.QHBoxLayout(); row.addWidget(self.ed_sr_res); row.addWidget(self.btn_sr_re)
        wrap = QtWidgets.QWidget(); wrap.setLayout(row); sr.addRow("Resource", wrap)

        self.sr_body = QtWidgets.QWidget()
        sr_body_form = QtWidgets.QFormLayout(self.sr_body)

        self.spn_of = QtWidgets.QDoubleSpinBox(); self.spn_of.setRange(0.0, 250000.0); self.spn_of.setDecimals(3); self.spn_of.setValue(4.0)
        self.spn_oa = QtWidgets.QDoubleSpinBox(); self.spn_oa.setRange(0.0, 5.0); self.spn_oa.setDecimals(3); self.spn_oa.setValue(0.0)
        sr_body_form.addRow("OF. Frequency (Hz)", self.spn_of)
        sr_body_form.addRow("OA. Level (V rms)", self.spn_oa)

        # Sensitivity（SEN 1..27）
        self.cmb_sen = QtWidgets.QComboBox()
        # 這裡給出常見 7265 的 1..27 檔；若你有自訂表，改成你的。
        sen_items = [
            "1: 2 nV", "2: 5 nV", "3: 10 nV", "4: 20 nV", "5: 50 nV", "6: 100 nV",
            "7: 200 nV", "8: 500 nV", "9: 1 µV", "10: 2 µV", "11: 5 µV", "12: 10 µV",
            "13: 20 µV", "14: 50 µV", "15: 100 µV", "16: 200 µV", "17: 500 µV",
            "18: 1 mV", "19: 2 mV", "20: 5 mV", "21: 10 mV", "22: 20 mV", "23: 50 mV",
            "24: 100 mV", "25: 200 mV", "26: 500 mV", "27: 1 V"
        ]
        self.cmb_sen.addItems(sen_items)
        self.cmb_sen.setCurrentIndex(20)  # 18: 1 mV
        sr_body_form.addRow("Sensitivity (SEN)", self.cmb_sen)

        self.cmb_tc_sr = QtWidgets.QComboBox()
        _tc_table = [10e-6,20e-6,40e-6,80e-6,160e-6,320e-6,640e-6,5e-3,10e-3,20e-3,50e-3,0.1,0.2,0.5,1.0,2.0,5.0,10.0,20.0,50.0,100.0,200.0,500.0,1e3,2e3,5e3,10e3,20e3,50e3]
        for t in _tc_table: self.cmb_tc_sr.addItem(f"{t:g} s")
        self.cmb_tc_sr.setCurrentIndex(14)  # 1 s
        sr_body_form.addRow("Time Constant", self.cmb_tc_sr)

        self.chk_ramp_sr = QtWidgets.QCheckBox("Ramp amplitude (1 s/step)"); self.chk_ramp_sr.setChecked(True)
        self.spn_steps_sr = QtWidgets.QSpinBox(); self.spn_steps_sr.setRange(3,10); self.spn_steps_sr.setValue(5)
        box = QtWidgets.QHBoxLayout(); box.addWidget(self.chk_ramp_sr); box.addWidget(QtWidgets.QLabel("Steps")); box.addWidget(self.spn_steps_sr)
        wrap2 = QtWidgets.QWidget(); wrap2.setLayout(box); sr_body_form.addRow(wrap2)

        self.btn_apply_sr = QtWidgets.QPushButton("套用（7265）")
        sr_body_form.addRow(self.btn_apply_sr)
        sr.addRow(self.sr_body)
        self.tabs.addTab(self.pg_sr, "SR 7265")

        # 事件：Reconnect
        self.btn_nf_re.clicked.connect(lambda: self.reconnectRequested.emit("5610B", self.ed_nf_res.text().strip()))
        self.btn_sr_re.clicked.connect(lambda: self.reconnectRequested.emit("7265", self.ed_sr_res.text().strip()))
        
        # AUT 立即送
        self.chk_aut.toggled.connect(self._toggle_aut)

        # Apply
        self.btn_apply_nf.clicked.connect(self._apply_nf)
        self.btn_apply_sr.clicked.connect(self._apply_sr)

        # NF 動態提示與防呆
        for w in (self.spn_frq_cnt, self.cmb_frq_rng, self.spn_ofq_cnt, self.cmb_ofq_rng, self.spn_olv_cnt, self.cmb_olv_rng, self.cmb_bss):
            if hasattr(w, "valueChanged"): w.valueChanged.connect(self._on_nf_change)
            elif hasattr(w, "currentIndexChanged"): w.currentIndexChanged.connect(self._on_nf_change)
        self.cmb_avm.currentIndexChanged.connect(self._on_avm_changed)
        self._on_avm_changed(0)
        self._on_nf_change()

    # -- 切換使用中的 lock-in 與頁面 --
    def set_lockin(self, lk, model: str = "Dummy", resource: str = ""):
        self.lockin = lk
        self.model = (model or "Dummy").upper()
        self.resource = resource

        if self.model == "5610B":
            self.tabs.setCurrentWidget(self.pg_nf)
        elif self.model == "7265":
            self.tabs.setCurrentWidget(self.pg_sr)

        from drivers.lockin import LockInNF5610B, LockInSR7265
        nf_ok = isinstance(self.lockin, LockInNF5610B)
        sr_ok = isinstance(self.lockin, LockInSR7265)

        # ★ 只切換 body 的可用性；資源列與重新連線保持可按
        self.nf_body.setEnabled(nf_ok)
        self.sr_body.setEnabled(sr_ok)

        # Apply 鍵在未連線時也順便灰
        self.btn_apply_nf.setEnabled(nf_ok)
        self.btn_apply_sr.setEnabled(sr_ok)



    # --------- NF：即時提示與防呆 ----------
    def _on_nf_change(self):
        # FRQ 實值
        rng = 1 + self.cmb_frq_rng.currentIndex()
        cnt = self.spn_frq_cnt.value()
        mul = {1:0.1, 2:1, 3:10, 4:100}[rng]
        real = cnt * mul
        self.lbl_frq_tip.setText("→ %.3f Hz" % (real if real < 1000 else real))
        # OFQ 實值 + 邊界
        rng2 = 1 + self.cmb_ofq_rng.currentIndex()
        cnt2 = self.spn_ofq_cnt.value()
        mul2 = {1:0.1, 2:1, 3:10, 4:100}[rng2]
        real2 = cnt2 * mul2
        self.lbl_ofq_tip.setText("→ %.3f Hz" % (real2 if real2 < 1000 else real2))
        ok_frq = (cnt >= (5 if rng == 1 else 10))
        ok_ofq = (cnt2 >= (5 if rng2 == 1 else 100))
        self.spn_frq_cnt.setStyleSheet("" if ok_frq else "background:#ffcccc;")
        self.spn_ofq_cnt.setStyleSheet("" if ok_ofq else "background:#ffcccc;")
        # OLV 實值 + 上限
        rng3 = self.cmb_olv_rng.currentIndex()  # 0..2
        cnt3 = self.spn_olv_cnt.value()
        facv = {0:0.0001, 1:0.001, 2:0.01}[rng3]
        v = cnt3 * facv
        self.lbl_olv_tip.setText("→ %.3f V" % v if v>=0.1 else "→ %.1f mV" % (v*1000))
        vmax = {0:0.0255, 1:0.255, 2:2.55}[rng3]
        ok_olv = (v <= vmax)
        self.spn_olv_cnt.setStyleSheet("" if ok_olv else "background:#ffcccc;")
        # BSS 顯示（滿量程）
        bss_txt = self.cmb_bss.currentText().split(": ", 1)[-1]
        # 按鈕可按？
        self.btn_apply_nf.setEnabled(ok_frq and ok_ofq and ok_olv and not isinstance(self.lockin, LockInDummy))

    def _on_avm_changed(self, idx):
        self.spn_avt.setEnabled(idx != 0)

    # --------- NF：AUT toggle（立即送） ----------
    def _toggle_aut(self, on: bool):
        try:
            self.lockin.set_param(aut_enable=bool(on))
        except Exception:
            pass

    # --------- NF：套用（含 Ramp on OLV） ----------
    def _apply_nf(self):
        base = dict(
            ref_mode      = int(self.cmb_brm.currentIndex()),
            bfr_range     = int(self.cmb_bfr.currentIndex()),
            fmo_mode      = int(self.cmb_fmo.currentText().split(":")[0]),
            frq_count     = int(self.spn_frq_cnt.value()),
            frq_range     = int(self.cmb_frq_rng.currentIndex()+1),
            btc_index     = int(self.cmb_btc.currentIndex()),
            bss_index     = int(self.cmb_bss.currentData()),  # -2..12
            ofq_count     = int(self.spn_ofq_cnt.value()),
            ofq_range     = int(self.cmb_ofq_rng.currentIndex()+1),
            avm_mode      = int(self.cmb_avm.currentIndex()),
            avt_exp       = int(self.spn_avt.value()),
        )
        try:
            self.lockin.set_param(**base)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "NF 設定失敗", str(e))
            return

        target_cnt = int(self.spn_olv_cnt.value())
        rng = int(self.cmb_olv_rng.currentIndex())
        steps = int(self.spn_steps_nf.value())

        if not self.chk_ramp_nf.isChecked():
            try: self.lockin.set_param(olv_count=target_cnt, olv_range=rng)
            except Exception as e: QtWidgets.QMessageBox.warning(self, "NF 設定失敗", str(e))
            else: self._amp_last = target_cnt
            return

        start = int(getattr(self, "_amp_last", 0))
        seq = []
        for i in range(1, steps+1):
            v = round(start + (target_cnt - start)*i/steps)
            if not seq or v != seq[-1]: seq.append(v)

        self.btn_apply_nf.setEnabled(False)
        def _run():
            err = None
            try:
                for v in seq:
                    self.lockin.set_param(olv_count=int(v), olv_range=rng)
                    time.sleep(1.0)
                self.lockin.set_param(olv_count=target_cnt, olv_range=rng)
            except Exception as e:
                err = e
            QtCore.QMetaObject.invokeMethod(self, "_done_nf", QtCore.Qt.QueuedConnection, QtCore.Q_ARG(object, err))
        t = QtCore.QThread(self); t.run = _run
        self._nf_th = t; t.start()

    @QtCore.pyqtSlot(object)
    def _done_nf(self, err):
        self.btn_apply_nf.setEnabled(True)
        if err: QtWidgets.QMessageBox.warning(self, "NF Ramp 失敗", str(err))
        else: self._amp_last = int(self.spn_olv_cnt.value())
        self._nf_th = None

    # --------- 7265：讀回 / 套用（含 Ramp on OA） ----------
    def _apply_sr(self):
        base = dict(
            osc_freq_hz = float(self.spn_of.value()),
            sens_idx    = int(self.cmb_sen.currentIndex() + 1),   # 1..27
            tc_index    = int(self.cmb_tc_sr.currentIndex()),
        )
        try:
            self.lockin.set_param(**base)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "7265 設定失敗", str(e))
            return

        target = float(self.spn_oa.value())
        steps = int(self.spn_steps_sr.value())
        if not self.chk_ramp_sr.isChecked():
            try: self.lockin.set_param(osc_level_vrms=target)
            except Exception as e: QtWidgets.QMessageBox.warning(self, "7265 設定失敗", str(e))
            else: self._amp_last = target
            return

        start = float(getattr(self, "_amp_last", 0.0))
        seq = []
        for i in range(1, steps+1):
            v = round(start + (target - start)*i/steps, 6)
            if not seq or v != seq[-1]: seq.append(v)

        self.btn_apply_sr.setEnabled(False)
        def _run():
            err = None
            try:
                for v in seq:
                    self.lockin.set_param(osc_level_vrms=max(0.0, min(5.0, v)))
                    time.sleep(1.0)
                self.lockin.set_param(osc_level_vrms=target)
            except Exception as e:
                err = e
            QtCore.QMetaObject.invokeMethod(self, "_done_sr", QtCore.Qt.QueuedConnection, QtCore.Q_ARG(object, err))
        t = QtCore.QThread(self); t.run = _run
        self._sr_th = t; t.start()


    @QtCore.pyqtSlot(object)
    def _done_sr(self, err):
        self.btn_apply_sr.setEnabled(True)
        if err: QtWidgets.QMessageBox.warning(self, "7265 Ramp 失敗", str(err))
        else: self._amp_last = float(self.spn_oa.value())
        self._sr_th = None

    def _set_page_enabled(self, which: str, connected: bool):
        if which == "5610B":
            # 除了 Resource + 重新連線，其餘都鎖
            keep = {self.ed_nf_res, self.btn_nf_re}
            for w in self.pg_nf.findChildren((QtWidgets.QWidget,)):
                if w is self.pg_nf: continue
                w.setEnabled(connected or (w in keep))
        elif which == "7265":
            keep = {self.ed_sr_res, self.btn_sr_re}
            for w in self.pg_sr.findChildren((QtWidgets.QWidget,)):
                if w is self.pg_sr: continue
                w.setEnabled(connected or (w in keep))
