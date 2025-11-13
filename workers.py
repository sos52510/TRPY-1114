import numpy as np
import time
from PyQt5 import QtCore


class ScanWorker(QtCore.QThread):
    # ev, x/edc, y/edc, edc
    point_ready   = QtCore.pyqtSignal(float, float, float, float)
    # ev_arr, x_arr, y_arr
    run_complete  = QtCore.pyqtSignal(object, object, object)

    def __init__(self, lockin, motor, idx_arr, ev_arr, repeat: int, ui_widget, ndf_lock=None):
        """
        ndf_lock: None 或 dict(setpoint, tol_pct, coarse, fine, poll_ms)
        - None 時，會在 run() 開頭嘗試從 self.ui.window().ndf_panel 取用
        """
        super().__init__()
        self.lockin   = lockin
        self.motor    = motor
        self.idx_arr  = idx_arr
        self.ev_arr   = ev_arr
        self.repeat   = repeat
        self.ui       = ui_widget
        self.ndf_lock = ndf_lock
        self._paused  = False

    # ---------- pause / helpers ----------

    def set_paused(self, v: bool):
        self._paused = bool(v)

    def is_paused(self) -> bool:
        return self._paused

    def _wait_with_checks(self, sec: float):
        """可被中斷/暫停的 sleep；避免 GUI 無回應。"""
        deadline = time.time() + max(0.0, float(sec))
        while time.time() < deadline:
            if self.isInterruptionRequested():
                return False
            while self._paused:
                if self.isInterruptionRequested():
                    return False
                self.msleep(30)
            self.msleep(10)
        return True

    def _read_tau(self) -> float:
        """讀 lock-in 的 time constant（秒）。失敗回退 0.5 s。"""
        try:
            return float(self.lockin.time_constant())
        except Exception:
            return 0.5

    def _maybe_get_ndf_lock_from_ui(self):
        """建構子沒帶 ndf_lock 時，從 UI（NDF 分頁）抓一次。"""
        try:
            ndf = getattr(self.ui.window(), "ndf_panel", None)
        except Exception:
            ndf = None
        if not ndf:
            return None
        try:
            if ndf.chk_run_scan.isChecked():
                return dict(
                    setpoint=float(ndf.spn_set.value()),
                    tol_pct =float(ndf.spn_tol.value()),
                    coarse  =int(ndf.spn_coa.value()),
                    fine    =int(ndf.spn_fin.value()),
                    poll_ms =int(ndf.spn_poll.value()),
                )
        except Exception:
            return None
        return None

    def _jog_ndf(self, steps: int):
        """對 N 軸做相對步進（正負皆可）。優先 send_raw；否則相容流程。"""
        if steps == 0:
            return
        cmd = f"NJG{steps:+d}"  # e.g. +50 / -50
        # 1) 直接用 driver 的 send_raw
        send_raw = getattr(self.motor, "send_raw", None)
        if callable(send_raw):
            send_raw(cmd, expect_reply=True)
            return
        # 2) 相容：_write + _wait_ok / _wait_ack_ok / _send_and_wait_ok
        _write = (getattr(self.motor, "_write_line", None) or
                  getattr(self.motor, "_write", None))
        _wait = (getattr(self.motor, "_send_and_wait_ok", None) or
                 getattr(self.motor, "_wait_ack_ok", None) or
                 getattr(self.motor, "_wait_ok", None))
        if callable(_write) and callable(_wait):
            _write(cmd)
            _wait(30.0)
            return
        # 3) 沒有就放掉（不拋例外，避免掃描中斷）
        return

    def _lock_until_stable(self, setpoint, tol_pct, coarse, fine, poll_ms, timeout_s=12.0):
        """
        阻塞式 NDF 自動鎖定（只動 N 軸）：
        - 未達 setpoint±tol% 前不取樣 XY
        - 需連續命中 hit_need 次才算鎖住
        - 誤差大時自適應放大步長（減少握手次數）
        """
        t0 = time.time()
        last_sign = 0
        hit_consec, hit_need = 0, 3   # 連續 3 次達標

        while True:
            if self.isInterruptionRequested():
                return False

            # 讀 EDC（XY 此處不用）
            try:
                _, _, edc = self.lockin.read_xyz()
            except Exception:
                edc = 0.0

            err = float(setpoint) - float(edc)
            tol = abs(float(setpoint)) * (float(tol_pct) / 100.0)

            if abs(err) <= tol:
                hit_consec += 1
                if hit_consec >= hit_need:
                    return True
            else:
                hit_consec = 0

            # 自適應步長：誤差越大，步長越大（上限 5×coarse）
            mag  = abs(err) / (tol if tol > 1e-12 else 1.0)
            mult = 1 if mag < 2 else (2 if mag < 4 else (3 if mag < 6 else 5))
            sign = 1 if err > 0 else -1
            base = int(coarse) if (last_sign == 0 or sign == last_sign) else int(fine)
            steps = max(1, min(5 * int(coarse), base * mult))
            last_sign = sign

            try:
                self._jog_ndf(sign * steps)
            except Exception:
                pass

            if not self._wait_with_checks(max(0.05, float(poll_ms) / 1000.0)):
                return False

            if time.time() - t0 > float(timeout_s):
                return False

    # ---------- thread main ----------

    def run(self) -> None:
        # 若建構子沒帶 ndf_lock，嘗試一次從 UI 讀
        if self.ndf_lock is None:
            self.ndf_lock = self._maybe_get_ndf_lock_from_ui()

        for _ in range(int(self.repeat)):
            if self.isInterruptionRequested():
                return

            xs, ys = [], []

            for idx, ev in zip(self.idx_arr, self.ev_arr):
                # (1) 先移 Grating（阻塞、等 OK）
                self.motor.goto(int(idx))
                if self.isInterruptionRequested():
                    return

                # (2) 若啟用 NDF → 鎖到 EDC 達標（未達標前不取樣 XY）
                if self.ndf_lock:
                    ok = self._lock_until_stable(**self.ndf_lock)
                    if self.isInterruptionRequested():
                        return
                    # 若你希望「鎖不到就跳過該點」可改成：
                    # if not ok: continue

                # (3) settle（沿用你原本邏輯 5τ；但用可中斷的 wait）
                tau    = self._read_tau()
                settle = 5.0 * tau
                if not self._wait_with_checks(settle if settle > 0.05 else 0.05):
                    return

                # (4) 取樣 XYEDC；若 EDC==0 → 結束並彈錯
                x, y, edc = self.lockin.read_xyz()
                if edc == 0:
                    try:
                        QtCore.QMetaObject.invokeMethod(
                            self.ui,
                            "show_error_dialog",
                            QtCore.Qt.QueuedConnection,
                            QtCore.Q_ARG(str, f"{ev:.3f} eV: EDC = 0; aborted"),
                        )
                    except Exception:
                        pass
                    return

                # (5) 正規化並回報
                xs.append(x / edc)
                ys.append(y / edc)
                self.point_ready.emit(float(ev), float(xs[-1]), float(ys[-1]), float(edc))

            # (6) 回報一輪完成
            self.run_complete.emit(self.ev_arr.copy(), np.asarray(xs), np.asarray(ys))


class AutoCheckWorker(QtCore.QThread):
    progress = QtCore.pyqtSignal(int)  # 0..100
    finished = QtCore.pyqtSignal(str)  # ""=OK；非空=錯誤訊息

    def __init__(self, motor, idx0: int, idx1: int):
        super().__init__()
        self.motor = motor
        self.idx0  = int(round(idx0))  # start
        self.idx1  = int(round(idx1))  # end

    def _iter_path(self, a: int, b: int):
        if a == b:
            return []
        step = 1 if b >= a else -1
        # 包含終點（逐點走，才能驗步、也讓進度條線性）
        return list(range(a, b + step, step))

    def run(self) -> None:
        try:
            pos_now = int(getattr(self.motor, "position", self.idx0))
        except Exception:
            pos_now = self.idx0

        # 三段路徑：pos→start→end→start
        seq = []
        seq += self._iter_path(pos_now, self.idx0)
        seq += self._iter_path(self.idx0, self.idx1)
        seq += self._iter_path(self.idx1, self.idx0)

        total = max(len(seq), 1)
        done  = 0

        for idx in seq:
            if self.isInterruptionRequested():
                self.finished.emit("中斷")
                return
            try:
                self.motor.goto(int(idx))
            except Exception as e:
                self.finished.emit(str(e))
                return
            done += 1
            self.progress.emit(int(done / total * 100))
            time.sleep(0.02)

        self.finished.emit("")


class MotorMoveWorker(QtCore.QThread):
    # 把真正位置回傳給 GUI
    finished = QtCore.pyqtSignal(int)

    def __init__(self, motor, idx, parent=None):
        super().__init__(parent)
        self.motor = motor
        self.idx   = int(idx)

    def run(self):
        self.motor.goto(self.idx)
        self.finished.emit(int(self.idx))
