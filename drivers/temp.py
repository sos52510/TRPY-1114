# drivers/temp.py
from __future__ import annotations
import re

def _clean(s: str) -> str:
    if isinstance(s, bytes):
        s = s.decode("ascii", "ignore")
    s = s.replace("\x00", "")
    return "".join(ch for ch in s if ch >= " " or ch == " ").strip()

def _first_float(s: str, default=float("nan")) -> float:
    m = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", s or "")
    return float(m.group(0)) if m else default

# drivers/temp.py
class TempControllerBase:
    """抽象基底；GUI 只呼叫這些介面。"""
    def __init__(self, resource: str, timeout_ms: int = 5000):
        import pyvisa
        rm = pyvisa.ResourceManager()
        self.inst = rm.open_resource(resource)
        self.inst.timeout = int(timeout_ms)

        # 先用 \n，失敗再自動改 \r\n
        try:
            self.inst.read_termination  = '\n'
            self.inst.write_termination = '\n'
            self.inst.encoding = 'ascii'
        except Exception:
            pass

        # RS-232 情境常見參數（USB-TMC 會忽略；設定失敗就跳過）
        try:
            self.inst.baud_rate = 57600
            self.inst.data_bits = 8
            self.inst.stop_bits = 1
            self.inst.parity    = pyvisa.constants.Parity.NONE
        except Exception:
            pass

        # 驗證並 fallback
        try:
            _ = self.inst.query("*IDN?")
        except Exception:
            try:
                self.inst.read_termination  = '\r\n'
                self.inst.write_termination = '\r\n'
                _ = self.inst.query("*IDN?")
            except Exception:
                pass

        self._resource = resource

    def name(self) -> str:
        return self.__class__.__name__

    # ----- 必備 -----
    def identify_ok(self) -> bool:
        raise NotImplementedError

    def idn_string(self) -> str:
        try:
            return _clean(self.inst.query("*IDN?"))
        except Exception:
            return ""

    def read_temperature(self, sensor: str = "A") -> float:
        raise NotImplementedError

    def set_setpoint(self, loop: int = 1, value: float = 300.0) -> None:
        raise NotImplementedError

    def get_setpoint(self, loop: int = 1) -> float:
        raise NotImplementedError

    def set_heater_range(self, loop: int = 1, code: int = 0) -> None:
        raise NotImplementedError

    def control_mode(self, loop: int = 1, mode: str = "closed") -> None:
        raise NotImplementedError

    def set_pid(self, loop: int = 1, p: float = 10.0, i: float = 30.0, d: float = 0.0) -> None:
        raise NotImplementedError

    def close(self) -> None:
        try:
            self.inst.close()
        except Exception:
            pass



# --- Cryo-con 32B：嚴格僅 ID 字串比對；允許退而求其次用 VER? ---
class Cryocon32B(TempControllerBase):
    def identify_ok(self) -> bool:
        # 1) *IDN? 必須明確含 CRYO/CRYOCON 與 32/32B
        try:
            s = _clean(self.inst.query("*IDN?")).upper()
            if ("CRYO" in s or "CRYOCON" in s) and ("32" in s or "32B" in s):
                return True
        except Exception:
            pass
        # 2) 有些 32B 不支援 *IDN?；容許 VER?，但仍需包含 32
        try:
            s = _clean(self.inst.query("VER?")).upper()
            if ("CRYO" in s or "CRYOCON" in s) and ("32" in s or "32B" in s):
                return True
        except Exception:
            pass
        # 3) 絕不以 SETP?/KRDG?/INP? 的讀值當作「連線成功」
        return False

    def read_temperature(self, sensor: str = "A") -> float:
        for cmd in (f"INP? {sensor}", f"KRDG? {sensor}"):
            try:
                s = _clean(self.inst.query(cmd))
                v = _first_float(s)
                if v == v:
                    return v
            except Exception:
                continue
        raise RuntimeError("32B read_temperature failed")

    def set_setpoint(self, loop: int = 1, value: float = 300.0) -> None:
        self.inst.write(f"SETP {int(loop)}, {float(value)}")

    def get_setpoint(self, loop: int = 1) -> float:
        s = _clean(self.inst.query(f"SETP? {int(loop)}"))
        return _first_float(s)

    def set_heater_range(self, loop: int = 1, code: int = 0) -> None:
        self.inst.write(f"RANGE {int(loop)}, {int(code)}")

    # 在 Cryocon32B 類裡把 control_mode 改成 no-op（不送 OUTMODE）
    def control_mode(self, loop: int = 1, mode: str = "closed") -> None:
        # TODO: 之後若要支援 32B 的開/閉迴路，改成 32B 正確的語法
        return

    def set_pid(self, loop: int = 1, p: float = 10.0, i: float = 30.0, d: float = 0.0) -> None:
        self.inst.write(f"PID {int(loop)}, {float(p)}, {float(i)}, {float(d)}")


# ---------------- Lake Shore 335 ----------------
class LakeShore335(TempControllerBase):
    def identify_ok(self) -> bool:
        try:
            s = _clean(self.inst.query("*IDN?")).upper()
            return ("LAKESHORE" in s) and ("335" in s or "MODEL335" in s)
        except Exception:
            return False

    def read_temperature(self, sensor: str = "A") -> float:
        s = _clean(self.inst.query(f"KRDG? {sensor}"))
        return _first_float(s)

    def set_setpoint(self, loop: int = 1, value: float = 300.0) -> None:
        self.inst.write(f"SETP {int(loop)},{float(value)}")

    def get_setpoint(self, loop: int = 1) -> float:
        s = _clean(self.inst.query(f"SETP? {int(loop)}"))
        return _first_float(s)

    def set_heater_range(self, loop: int = 1, code: int = 0) -> None:
        self.inst.write(f"RANGE {int(loop)},{int(code)}")

    # 1) 對話框用：四參數 OUTMODE（唯一真正下指令的入口）
    def apply_outmode(self, output: int, mode_code: int, input_code: int, powerup_code: int) -> None:
        # 若你有 _w/_q 包裝就用 self._w；沒有就用 self.inst.write
        try:
            self._w  # type: ignore[attr-defined]
            self._w(f"OUTMODE {int(output)},{int(mode_code)},{int(input_code)},{int(powerup_code)}")
        except Exception:
            self.inst.write(f"OUTMODE {int(output)},{int(mode_code)},{int(input_code)},{int(powerup_code)}")

    # 2) 套用鍵用：只改 mode，保留 input/powerup（會委派到 apply_outmode）
    def control_mode(self, loop: int = 1, mode: str = "closed") -> None:
        m = str(mode).lower()
        mode_code = 1 if m.startswith("c") else (3 if m.startswith("o") else 0)  # 1=Closed, 3=Open, 0=Off

        # 讀現況 OUTMODE? 取得 input/powerup；讀不到就預設 A/不自啟
        try:
            try:
                self._q  # type: ignore[attr-defined]
                s = self._q(f"OUTMODE? {int(loop)}")
            except Exception:
                s = self.inst.query(f"OUTMODE? {int(loop)}")
            nums = [int(x) for x in re.findall(r"-?\d+", s)]
            inp = nums[1] if len(nums) >= 2 else 1   # 1=A, 2=B
            pwr = nums[2] if len(nums) >= 3 else 0   # 0=不自動, 1=自動
        except Exception:
            inp, pwr = 1, 0

        self.apply_outmode(loop, mode_code, inp, pwr)


# ---------------- Lake Shore 336 ----------------
class LakeShore336(LakeShore335):
    def identify_ok(self) -> bool:
        try:
            s = _clean(self.inst.query("*IDN?")).upper()
            return ("LAKESHORE" in s) and ("336" in s or "MODEL336" in s)
        except Exception:
            return False

    # LakeShore336 (可直接繼承 335 的 control_mode)

    # 1) 對話框用：四參數 OUTMODE（唯一真正下指令的入口）
    def apply_outmode(self, output: int, mode_code: int, input_code: int, powerup_code: int) -> None:
        # 若你有 _w/_q 包裝就用 self._w；沒有就用 self.inst.write
        try:
            self._w  # type: ignore[attr-defined]
            self._w(f"OUTMODE {int(output)},{int(mode_code)},{int(input_code)},{int(powerup_code)}")
        except Exception:
            self.inst.write(f"OUTMODE {int(output)},{int(mode_code)},{int(input_code)},{int(powerup_code)}")

    # 2) 套用鍵用：只改 mode，保留 input/powerup（會委派到 apply_outmode）
    def control_mode(self, loop: int = 1, mode: str = "closed") -> None:
        m = str(mode).lower()
        mode_code = 1 if m.startswith("c") else (3 if m.startswith("o") else 0)  # 1=Closed, 3=Open, 0=Off

        # 讀現況 OUTMODE? 取得 input/powerup；讀不到就預設 A/不自啟
        try:
            try:
                self._q  # type: ignore[attr-defined]
                s = self._q(f"OUTMODE? {int(loop)}")
            except Exception:
                s = self.inst.query(f"OUTMODE? {int(loop)}")
            nums = [int(x) for x in re.findall(r"-?\d+", s)]
            inp = nums[1] if len(nums) >= 2 else 1   # 1=A, 2=B
            pwr = nums[2] if len(nums) >= 3 else 0   # 0=不自動, 1=自動
        except Exception:
            inp, pwr = 1, 0

        self.apply_outmode(loop, mode_code, inp, pwr)


# ---------------- Factory ----------------
def create_temp_controller(model: str, resource: str | None = None) -> TempControllerBase:
    m = (model or "").strip().upper()
    if m == "32B":
        resource = resource or "GPIB0::12::INSTR"
        return Cryocon32B(resource)
    if m == "335":
        resource = resource or "GPIB0::12::INSTR"
        return LakeShore335(resource)
    if m == "336":
        resource = resource or "GPIB0::13::INSTR"
        return LakeShore336(resource)
    raise ValueError(f"Unknown temperature controller model: {model!r}")
