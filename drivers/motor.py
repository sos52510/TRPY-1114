# drivers/motor.py
# ---------------------------------------------------------------------------
#  Arduino 韌體協定：
#    · G<pulse>  → 絕對脈衝定位，完成後回傳 "OK"
#    · S<idx>    → 同步軟體 idx，不動作
# ---------------------------------------------------------------------------

import sys, subprocess, time, threading
from typing import Optional
from serial.tools import list_ports  # NEW
# 置頂補：
import os, binascii
from datetime import datetime
# ---------- 自動確保 pyserial ----------
def _ensure_serial():
    try:
        import serial  # noqa: F401
    except ImportError:
        print('[motor] pyserial 缺失，嘗試安裝…')
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--user", "pyserial"])
        time.sleep(1)
    finally:
        global serial  # type: ignore
        import serial  # noqa: E402
_ensure_serial()
# --------------------------------------

try:
    from PyQt5.QtCore import QObject, pyqtSignal
except ImportError:
    class QObject: pass                        # type: ignore
    def pyqtSignal(*_a, **_k): return lambda f: f  # type: ignore

class MotorArduino(QObject):
    hitLimit        = pyqtSignal(int)
    positionChanged = pyqtSignal(int)

    BAUDRATE       = 115200
    TIMEOUT_BUFFER = 1.0         # s，加在估算時間後
    # ↓↓↓ 原本的 PULSE_PER_IDX / PULSE_TIME 改成「預設值」，實際跑用實例變數
    PULSE_PER_IDX_DEFAULT = 10       # 舊基準：DATA1=0.36°/step, C_rev=100 → 10 pulse/idx
    PULSE_TIME_DEFAULT    = 0.008    # 8 ms/step（=4ms 有訊號 + 4ms 休息）

    _lock = threading.Lock()

    def __init__(self, port: Optional[str] = None) -> None:
        super().__init__()
        _ensure_serial()
        import serial
        self._ser = serial.Serial(self._detect_port(port), self.BAUDRATE, timeout=0.1)
        time.sleep(1)
        self._ser.reset_input_buffer()
        self._pos_idx = 0

        # --- 實例參數（可被 Axis Settings 改動）---
        self._deg_per_step = 0.36
        self._c_rev        = 100
        self._nm_per_rev   = 100.0
        self._pulses_per_idx = self.PULSE_PER_IDX_DEFAULT
        self._pulse_time_s   = self.PULSE_TIME_DEFAULT

        # ★★★ 先初始化 debug / log（要在任何 drain / send_raw 之前）
        self._debug = os.getenv("MOTOR_DEBUG", "0") == "1"
        self._logf = None
        if self._debug:
            logpath = os.getenv("MOTOR_LOG", "motor_io.log")
            self._logf = open(logpath, "a", buffering=1, encoding="utf-8")
            t = time.strftime("%Y-%m-%d %H:%M:%S")
            self._log_line(f"---- SESSION START {t} port={self._ser.port} ----")
        print(f"[motor] debug={'on' if self._debug else 'off'} log={os.getenv('MOTOR_LOG','motor_io.log')}")

        import inspect
        self._where = f"{inspect.getfile(self.__class__)}:{inspect.getsourcelines(self.__class__)[1]}"
        assert hasattr(self, "_drain_input"), "MotorArduino 缺少 _drain_input（方法不在 class 或載錯模組）"
        print("[motor] Connected on", self._ser.port)
        print("[motor] using", self._where)

        # ★★★ 現在才做握手，log 才寫得進去
        self._drain_input(300)
        try:
            _rdy = self.send_raw("?", expect_reply=True, timeout=1.0)
            _ver = self.send_raw("V", expect_reply=True, timeout=1.0)
            print(f"[motor] handshaked: {(_rdy, _ver)}")
        except Exception as e:
            print(f"[motor] handshake failed: {e}")

        self._pending_target = None   # 例如 ("G", 1100) 或 ("N", 3456)

    def _log_line(self, s: str) -> None:
        if not getattr(self, "_debug", False):
            return
        try:
            # 確保資料夾存在
            if self._logf and hasattr(self._logf, "name"):
                logdir = os.path.dirname(self._logf.name)
                if logdir and not os.path.isdir(logdir):
                    os.makedirs(logdir, exist_ok=True)
        except Exception:
            pass

        try:
            tid = threading.get_ident()
            ts  = datetime.now().strftime('%H:%M:%S.%f')[:-3]  # 毫秒
            line = f"[{ts} T{tid}] {s}\n"
            if self._logf:
                self._logf.write(line)
                self._logf.flush()
                try:
                    os.fsync(self._logf.fileno())
                except Exception:
                    pass
            # 鏡射到主控台，便於即時觀察
            print("[motor-io]", line.rstrip("\n"))
        except Exception as e:
            # 最後保險：至少把錯誤丟到主控台
            print("[motor-io][log-error]", e, "msg=", s)


    def _hex(self, b: bytes) -> str:
        try:
            return binascii.hexlify(b).decode()
        except Exception:
             return ""

    def _log_tx(self, b: bytes) -> None:
        if self._debug:
            # 顯示字串樣貌與十六進位（可看見 0a 是否有送）
             self._log_line(f"TX> {repr(b)}  HEX={self._hex(b)}")

    def _log_rx(self, b: bytes) -> None:
        if self._debug:
            self._log_line(f"RX< {repr(b)}  HEX={self._hex(b)}")

    def _send_line(self, cmd: str) -> None:
        """統一送指令：強制用 CR+LF 結尾並 flush。"""
        data = (cmd or "").strip() + "\r\n"           # 先組字串
        b = data.encode("utf-8", errors="ignore")     # 再一次轉 bytes
        self._log_tx(b)
        self._ser.write(b)
        self._ser.flush()

    def _drain_input(self, drain_ms: int = 50) -> None:
        try:
            self._ser.reset_input_buffer()
        except Exception:
            pass
        t0 = time.time()
        while (time.time() - t0) * 1000.0 < drain_ms:
            if self._ser.in_waiting:
                line = self._ser.readline()
                if line:
                    self._log_rx(line)
            else:
                time.sleep(0.01)

    # ---------------- 公開屬性 ----------------
    # ★ 新增：只等 OK 的小工具
    def _wait_ok_only(self, timeout: float = 1.5) -> None:
        t0 = time.time()
        while time.time() - t0 < timeout:
            line = self._ser.readline()
            if line:
                self._log_rx(line)
                if line.decode(errors="ignore").strip().upper() == "OK":
                    return
            time.sleep(0.01)
        raise TimeoutError("no OK (sync)")

    @property
    def position(self) -> int:
        return int(self._pos_idx)

    @position.setter
    def position(self, idx: int) -> None:
        try:
            i = int(idx)
        except Exception:
            i = 0
        steps = int(round(i * self._pulses_per_idx))
        with self._lock:
            self._pos_idx = i
            # ★ 同步給韌體：S<steps>（這個指令是 OK-only）
            try:
                self._drain_input()
                self._send_line(f"S{steps}")
                self._wait_ok_only(1.0)
                self._log_line(f"sync S: idx={i} -> steps={steps} OK")
            except Exception as e:
                self._log_line(f"sync S failed: {e}")
        # 廣播給 UI
        try:
            self.positionChanged.emit(self._pos_idx)
        except Exception:
            pass

    # === 供 UI（Axis Settings）呼叫：設定 DATA1 / 計數器 / 光柵 ===
    def set_counter_params(self, deg_per_step: float, c_rev: int = 100) -> None:
        """以 DATA1 與計數器格數換算：每 1 idx 需幾個脈衝（pulse）"""
        self._deg_per_step = float(deg_per_step)
        self._c_rev = int(c_rev)
        steps_per_rev = 360.0 / max(self._deg_per_step, 1e-9)
        self._pulses_per_idx = steps_per_rev / max(self._c_rev, 1)  # 動態決定
        # 不在這裡改 nm/rev；那是 grating 設定，給 JOG/理論換算使用

    def set_grating_nm_per_rev(self, nm_per_rev: float) -> None:
        """1200→100, 600→200；供理論換算參考"""
        self._nm_per_rev = float(nm_per_rev)

    def pulses_per_nm(self) -> float:
        """理論：每 1 nm 需要幾步（pulse）"""
        steps_per_rev = 360.0 / max(self._deg_per_step, 1e-9)
        return steps_per_rev / max(self._nm_per_rev, 1e-9)

    def nm_per_idx(self) -> float:
        """理論：每 1 idx 對應幾 nm（與光柵、計數器有關）"""
        return float(self._nm_per_rev) / max(self._c_rev, 1)

    # === 供 UI（Axis Settings）呼叫：設定速度（ms/step）===
    def set_period_ms(self, axis: str, ms: float) -> None:
        with self._lock:  # ★ 加鎖
            axis = (axis or '').upper()
            ms = float(max(0.08, min(1000.0, ms)))
            cmd = "GPER" if axis == 'G' else ("NPER" if axis == 'N' else None)
            if not cmd:
                raise ValueError("axis must be 'G' or 'N'")
            self._drain_input()
            self._send_line(f"{cmd}{ms:.3f}")
            self._wait_ack_ok(0.8)
            if axis == 'G':
                self._pulse_time_s = ms / 1000.0

    def abort_all(self) -> None:
        with self._lock:  # ★ 加鎖
            self.send_raw("X", expect_reply=False)

    def abort_axis(self, axis: str) -> None:
        with self._lock:  # ★ 加鎖
            axis = (axis or '').upper()
            if axis == 'N':
                self.send_raw("NX", expect_reply=False)
            else:
                self.send_raw("X", expect_reply=False)

    def send_raw(self, cmd: str, expect_reply: bool = True, timeout: float = 5.0) -> str:
        with self._lock:  # ★★★ 關鍵：加鎖，避免和 goto() 搶 I/O
            cmd = (cmd or "").strip()
            if not cmd: return ""

            # 查詢/單行回覆類：直接讀一行（不等 ACK/OK）
            if expect_reply:
                self._drain_input()
                self._send_line(cmd)
                t0 = time.time()
                while time.time() - t0 < timeout:
                    line = self._ser.readline()
                    if line:
                        self._log_rx(line)
                        return line.decode(errors="ignore").strip()
                    time.sleep(0.01)
                raise TimeoutError(f"no reply for query: {cmd!r}")

            # 移動/設定類：ACK→OK
            self._drain_input()
            self._send_line(cmd)
            self._wait_ack_ok(estimated_s=timeout)
            return ""
    
    def _wait_ack_ok(self, estimated_s: float, ack_window_s: float = 2.0) -> None:
        t_ack_deadline = time.time() + max(0.05, ack_window_s)
        t_ok_deadline  = time.time() + max(0.5, float(estimated_s))
        saw_ack = False
        next_poll = time.time() + 8  # 每 0.2s 輪詢一次

        # Phase 1：等 ACK 或直接 OK
        while time.time() < t_ack_deadline:
            line = self._ser.readline()
            if not line:
                time.sleep(0.01); continue
            self._log_rx(line)
            s = line.decode(errors="ignore").strip().upper()
            if s == "OK":
                return
            if "ACK" in s:
                saw_ack = True
                break
            # 其它雜訊忽略

        # Phase 2：等 OK，同步啟動「到位輪詢」備援
        extended = False
        while True:
            now = time.time()
            # 到期：僅在看過 ACK 時延長一次
            if now >= t_ok_deadline:
                if saw_ack and not extended:
                    extra = max(3.0, 0.5 * max(estimated_s, 0.1))
                    t_ok_deadline = now + extra
                    extended = True
                    self._log_line(f"wait_ok extended by {extra:.2f}s (saw ACK)")
                else:
                    break

            # 有新回應？
            line = self._ser.readline()
            if line:
                self._log_rx(line)
                s = line.decode(errors="ignore").strip().upper()
                if s == "OK":
                    return
                # 其它字串忽略後繼續等

            # ★ 備援：如果看過 ACK 且知道本次目標，定期查位置判定完成
            if saw_ack and self._pending_target and now >= next_poll:
                axis, target = self._pending_target
                q = "QPOS?" if axis == "G" else "NQPOS?"
                self._send_line(q)
                qline = self._ser.readline()
                if qline:
                    self._log_rx(qline)
                    try:
                        pos = int(qline.decode(errors="ignore").strip())
                        if pos == int(target):
                            self._log_line(f"done by poll: pos={pos} target={target}")
                            return
                    except Exception:
                        pass
                next_poll = now + 8

            time.sleep(0.01)

        raise TimeoutError("no ack/ok (TIMEOUT)")

    def _wait_ok(self, estimated_s: float) -> None:
        """為相容舊呼叫點，轉呼叫萬用版。"""
        self._wait_ack_ok(estimated_s)

    # ---------------- 主要動作 ----------------
    # drivers/motor.py
    def goto(self, idx: int):
        """
        單一指令到位（不做逐步迴圈）：
        - 優先絕對定位：G{idx}
        - 失敗才退相對：JG{+/-delta}
        - 成功後立即同步 self.position
        """
        idx = int(round(idx))
        cur = int(getattr(self, "position", 0))

        # 若韌體的 G 吃「脈衝」請把下兩行換成你的換算：
        # pulses = int(round(self.idx_to_pulses(idx)))
        # cmd_abs = f"G{pulses}"
        cmd_abs = f"G{idx}"

        sr = getattr(self, "send_raw", None)

        # 絕對到位
        if callable(sr):
            try:
                sr(cmd_abs, expect_reply=True)
                self.position = idx
                return
            except Exception:
                pass

        # 相對一次到位
        delta = idx - cur
        if delta == 0:
            return
        try:
            if callable(sr):
                sr(f"JG{delta:+d}", expect_reply=True)
                self.position = idx
            else:
                # 相容路徑（可無視）
                _w = getattr(self, "_write_line", None) or getattr(self, "_write", None)
                _ok = getattr(self, "_send_and_wait_ok", None) or getattr(self, "_wait_ack_ok", None) or getattr(self, "_wait_ok", None)
                if callable(_w) and callable(_ok):
                    _w(f"JG{delta:+d}"); _ok(30.0)
                    self.position = idx
        except Exception:
            pass

    def close(self) -> None:
        if self._ser and self._ser.is_open:
            self._ser.close()

    # ---------------- 私有工具 ----------------
    def _detect_port(self, p_hint: Optional[str]) -> str:
        if p_hint:
            return p_hint
        ports = list(list_ports.comports())
        if not ports:
            raise RuntimeError("找不到任何 COM Port")
        # Heuristic ranking
        def score(p):
            s = (p.device or "").lower() + " " + (p.description or "").lower()
            sc = 0
            if "arduino" in s: sc += 5
            if "usb" in s: sc += 3
            if "ch340" in s or "cp210" in s or "ftdi" in s: sc += 2
            return sc
        ports.sort(key=score, reverse=True)
        return ports[0].device

    # ---------------- CLI 測試 ----------------
    @classmethod
    def cli(cls) -> None:
        m = cls()
        try:
            while True:
                raw = input("idx (q=quit)> ").strip()
                if raw.lower() in ("q", "quit"):
                    break
                if raw.isdigit():
                    m.goto(int(raw))
                    print("  ok")
        finally:
            m.close()

if __name__ == "__main__":
    MotorArduino.cli()
