from abc import ABC, abstractmethod
import time
from types import MappingProxyType               # 只需一次即可
import re
import math
try:
    import pyvisa
except Exception:
    pyvisa = None

##################################################
# 1. Lock-in 抽象層
##################################################
class LockInBase(ABC):
    @abstractmethod
    def set_param(self, **kwargs):...
    @abstractmethod
    def read_xyz(self):...
    @abstractmethod
    def name(self):...

# ================= NF 5610B =================
class LockInNF5610B(LockInBase):
    """
    5610B 驅動（依你的規格）：
      set_param(**kw) 支援鍵：
        ref_mode: 0..3                     → BRM
        bfr_range: 0..4                    → BFR
        fmo_mode: {0,1,2,30..38}           → FMO
        frq_count: int, frq_range: 1..4    → FRQ{count,range}
        ofq_count: int, ofq_range: 1..4    → OFQ{count,range}
        olv_count: 0..255, olv_range: 0..2 → OLV{count,range}
        btc_index: 0..9                    → BTC
        bss_index: -2..12                  → BSS（以整數原樣下發，允許負號）
        avm_mode: 0(None)/1(LIN)/2(EXP)    → AVM
        avt_exp:  0..9（只有 AVM!=0 才送）  → AVT
        aut_enable: bool                    → AUT0/1（獨立於 apply，你也可個別調用）
    """
    _TC_SEC_TABLE = [1e-3, 3e-3, 10e-3, 30e-3, 0.1, 0.3, 1.0, 3.0, 10.0, 30.0]

    def __init__(self, resource="GPIB0::2::INSTR", timeout_ms=3000):
        if pyvisa is None: raise RuntimeError("pyvisa not available")
        rm = pyvisa.ResourceManager()
        self.inst = rm.open_resource(resource)
        self.inst.timeout = timeout_ms
        try:
            self.inst.read_termination = "\r\n"
            self.inst.write_termination = "\r\n"
            self.inst.encoding = "ascii"
        except Exception:
            pass
        self._tc_last = 1.0

        try:
            self.inst.write("ODS47,4")
            self.inst.write("DDT434")
        except Exception:
            pass

    def name(self): return "NF 5610B"

    # 讀秒值（?BTC → 0000..0009）
    def time_constant(self) -> float:
        try:
            s = self.inst.query("?BTC")
            s = s.replace("\x00", "").strip()
            m = re.search(r"(\d+)", s)
            idx = int(m.group(1)) if m else 6
            val = self._TC_SEC_TABLE[max(0, min(9, idx))]
            self._tc_last = val
            return val
        except Exception:
            return getattr(self, "_tc_last", 1.0)

    def _qstr(self, cmd: str) -> str:
        """Query and return a cleaned ASCII string (strip NUL/controls)."""
        try:
            s = self.inst.query(cmd)
        except Exception:
            # 某些機器用另一種問法
            alt = (cmd.endswith("?") and (cmd[:-1] + "?")) or (cmd + "")
            s = self.inst.query(alt)
        if isinstance(s, bytes):
            s = s.decode("ascii", "ignore")
        s = s.replace("\x00", "")
        return "".join(ch for ch in s if ch >= " " or ch == " ").strip()

    def read_xyz(self):
        """
        依 ODS47,4：串流會依序輸出 X, Y, EXT DC 三個值。
        這裡每次讀值前送 OSS1 讓儀器吐一筆，再 read() 解析前三個浮點。
        """
        try:
            # 開始吐一筆
            self.inst.write("OSS1")
            # 讀一行
            s = self.inst.read()
            if isinstance(s, bytes):
                s = s.decode("ascii", "ignore")
            s = s.replace("\x00", "").strip()
            # 解析前三個數
            import re
            nums = re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", s)
            if len(nums) < 3:
                raise ValueError(f"Unexpected OSS/ODS reply: {s!r}")
            x, y, edc = float(nums[0]), float(nums[1]), float(nums[2])
            return x, y, edc
        except Exception as e:
            # 讓上層決定要不要重試；也可在這裡回 (nan, nan, nan)
            raise


    # 連線確認（?IDX 回 '5610B'）
    # 5610B 內（class LockInNF5610B）
    def identify_ok(self) -> bool:
        """用 ?IDX 確認是 5610B。"""
        try:
            s = self.inst.query("?IDX")
            s = s.replace("\x00", "").strip().upper()
            return "5610B" in s or "5610" in s
        except Exception:
            return False

    def set_param(self, **kw) -> None:
        g = kw.get
        cmds = []

        # -- Reference / Filter --
        if g("ref_mode") is not None:
            cmds.append(f"BRM{int(g('ref_mode'))}")            # 0..3

        if g("fmo_mode") is not None:
            fm = int(g("fmo_mode"))
            if fm in (0,1,2) or 30 <= fm <= 38:
                cmds.append(f"FMO{fm}")

        if g("bfr_range") is not None:
            br = int(g("bfr_range"))   # 0..4
            cmds.append(f"BFR{br}")

        # FRQ：count + range（1..4）
        if g("frq_count") is not None and g("frq_range") is not None:
            cnt = int(g("frq_count"))
            rng = int(g("frq_range"))
            # 防呆（依你規格）
            if rng == 1:
                cnt = max(5, min(1200, cnt))
            else:
                cnt = max(10, min(1200, cnt))
            cmds.append(f"FFQ{cnt},{rng}")

        # -- Time constant + Sensitivity --
        if g("btc_index") is not None:
            idx = max(0, min(9, int(g("btc_index"))))
            cmds.append(f"BTC{idx}")
            self._tc_last = self._TC_SEC_TABLE[idx]

        if g("bss_index") is not None:
            si = int(g("bss_index"))   # 允許負號
            cmds.append(f"BSS{si:+d}".replace("+", ""))  # BSS-2, BSS0, BSS12

        # -- Internal OSC --
        if g("ofq_count") is not None and g("ofq_range") is not None:
            cnt = int(g("ofq_count")); rng = int(g("ofq_range"))
            if   rng == 1: cnt = max(5,   min(1200, cnt))
            else:          cnt = max(100, min(1200, cnt))
            cmds.append(f"OFQ{cnt},{rng}")

        if g("olv_count") is not None and g("olv_range") is not None:
            cmds.append(f"OLV{int(g('olv_count'))},{int(g('olv_range'))}")

        # -- Average --
        if g("avm_mode") is not None:
            avm = int(g("avm_mode"))
            if avm in (0,1,2):
                cmds.append(f"AVM{avm}")
                if avm != 0 and g("avt_exp") is not None:
                    avt = max(0, min(9, int(g("avt_exp"))))
                    cmds.append(f"AVT{avt}")

        # -- Auto Tune（獨立；若你是從 UI toggle 呼叫，也可以只單獨傳 aut_enable）--
        if g("aut_enable") is not None:
            cmds.append(f"AUT{1 if g('aut_enable') else 0}")

        # 全部送出
        for c in cmds:
            try: self.inst.write(c)
            except Exception: pass

        # 固定 DDT434
        try:
            self.inst.write("ODS47,4")
            self.inst.write("DDT434")
        except Exception:
            pass


# ================= SR/EG&G 7265 =================
class LockInSR7265(LockInBase):
    _TC_SEC_TABLE = [
        10e-6, 20e-6, 40e-6, 80e-6, 160e-6, 320e-6, 640e-6,
        5e-3, 10e-3, 20e-3, 50e-3, 0.1, 0.2, 0.5,
        1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0, 200.0, 500.0,
        1e3, 2e3, 5e3, 10e3, 20e3, 50e3
    ]
    def __init__(self, resource="GPIB0::23::INSTR", timeout_ms=3000):
        if pyvisa is None: raise RuntimeError("pyvisa not available")
        rm = pyvisa.ResourceManager()
        self.inst = rm.open_resource(resource)
        self.inst.timeout = timeout_ms
        try:
            self.inst.read_termination = "\r\n"
            self.inst.write_termination = "\r\n"
            self.inst.encoding = "ascii"
        except Exception:
            pass
        self._adc_ch = 2
        self._tc_last = 1.0

    def name(self): return "SR/EG&G 7265"

    # ---- 安全查詢 ----
    def _qstr(self, cmd: str) -> str:
        s = self.inst.query(cmd)
        if isinstance(s, bytes):
            s = s.decode("ascii", "ignore")
        s = s.replace("\x00", "")
        return "".join(ch for ch in s if ch >= " " or ch == " ").strip()

    def _qfloat(self, cmd: str) -> float:
        s = self._qstr(cmd)
        m = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", s)
        if not m:
            raise ValueError(f"Unexpected numeric reply for {cmd!r}: {s!r}")
        return float(m.group(0))

    # ---- 讀值 API ----
    def time_constant(self) -> float:
        try:
            v = self._qfloat("TC.")
            self._tc_last = v
            return v
        except Exception:
            return getattr(self, "_tc_last", 1.0)

    def read_xyz(self):
        x = self._qfloat("X.")
        y = self._qfloat("Y.")
        edc = self._qfloat(f"ADC. {self._adc_ch}")  # Volts
        return x, y, edc

    def get_osc_freq_hz(self) -> float:  return self._qfloat("FRQ.")
    def get_osc_level_vrms(self) -> float: return self._qfloat("OA.")
    def get_tc_seconds(self) -> float:    return self._qfloat("TC.")
    # 7265 內（class LockInSR7265）
    def identify_ok(self) -> bool:
        """用 ID 確認是 7265。"""
        try:
            s = self.inst.query("ID")
            s = s.replace("\x00", "").strip().upper()
            return "7265" in s
        except Exception:
            return False

    def set_param(self, **kw) -> None:
        def clamp(v, lo, hi): return lo if v < lo else (hi if v > hi else v)
        g = kw.get
        cmds = []

        # 參考源（IE 0=INT, 1=EXT TTL, 2=EXT analog）
        ref = g("ref") or g("ref_source") or g("reference_source")
        if ref is not None:
            if isinstance(ref, str):
                m = {"int":0,"internal":0,"ext":1,"ext_ttl":1,"ttl":1,"ext_ana":2,"analog":2}
                code = m.get(ref.strip().lower(), 0)
            else:
                code = int(ref)
                code = code if code in (0,1,2) else 0
            cmds.append(f"IE {code}")

        # Sensitivity（SEN 1..27）
        if g("sens_idx") is not None:
            idx = clamp(int(g("sens_idx")), 1, 27)
            cmds.append(f"SEN {idx}")

        # Time constant（索引或秒數）
        if g("tc_index") is not None:
            idx = clamp(int(g("tc_index")), 0, 28)
            cmds.append(f"TC {idx}")
            try: self._tc_last = self._TC_SEC_TABLE[idx]
            except Exception: pass
        elif g("tc_seconds") is not None:
            tgt = float(g("tc_seconds"))
            idx = min(range(len(self._TC_SEC_TABLE)), key=lambda i: abs(self._TC_SEC_TABLE[i]-tgt))
            cmds.append(f"TC {idx}")
            self._tc_last = self._TC_SEC_TABLE[idx]

        # 斜率（SLOPE 0..3 ⇔ 6/12/18/24 dB/Oct）
        if g("slope") is not None:
            n = int(g("slope"))
            n = n if n in (0,1,2,3) else {6:0, 12:1, 18:2, 24:3}.get(n, 1)
            cmds.append(f"SLOPE {n}")

        # 內振盪器
        if g("osc_freq_hz") is not None:
            f = clamp(float(g("osc_freq_hz")), 0.0, 250_000.0)
            cmds.append(f"OF. {f:.6f}")      # Hz
        if g("osc_level_vrms") is not None:
            v = clamp(float(g("osc_level_vrms")), 0.0, 5.0)
            cmds.append(f"OA. {v:.6f}")      # Vrms

        if g("edc_adc_ch") is not None:
            ch = int(g("edc_adc_ch"))
            if ch in (1,2,3): self._adc_ch = ch

        for c in cmds:
            try: self.inst.write(c)
            except Exception: pass


# =============== 簡單工廠（保留） ===============
# 工廠：沒給 resource 用預設位址（5610B=2、7265=23）
def create_lockin(model: str, resource: str):
    model = (model or "").strip().upper()
    if model == "5610B":
        resource = resource or "GPIB0::2::INSTR"
        return LockInNF5610B(resource=resource)
    if model == "7265":
        resource = resource or "GPIB0::23::INSTR"
        return LockInSR7265(resource=resource)
    return LockInDummy()

##################################################
# 3. Dummy Lock‑in (離線模式)
##################################################
class LockInDummy(LockInBase):
    def __init__(self):
        # 供 settle 用的 τ（秒）
        self._tc_s = 1.0
        # 方便觀察發送指令
        try:
            self.log = open("dummy_lockin.log", "a", encoding="utf-8")
        except Exception:
            class _N: 
                def write(self, *_): pass
            self.log = _N()

    def time_constant(self) -> float:
        return self._tc_s

    def set_param(self, **kw):
        # 借用 NF 的對照（若無，就用簡化）
        try:
            nf = LockInNF5610B
            maps = {
                'ref_mode'   : nf._REF_MODE,
                'sensitivity': nf._SENS,
                'time_const' : nf._TIME_CONST,
                'filter_mode': nf._FMO,
            }
        except Exception:
            maps = {}

        cmd = []
        g = kw.get

        if g('ref_mode')      : cmd.append(f"BRM{maps.get('ref_mode',{}).get(g('ref_mode'),'?')}")
        if g('sensitivity')   : cmd.append(f"BSS{maps.get('sensitivity',{}).get(g('sensitivity'),'?')}")
        if g('time_const'):
            idx = maps.get('time_const',{}).get(g('time_const'))
            if idx is not None:
                self._tc_s = [0.0001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 30.0][idx]
                cmd.append(f"BTC{idx}")
        if g('filter_mode')   : cmd.append(f"FMO{maps.get('filter_mode',{}).get(g('filter_mode'),'?')}")

        # INT OSC
        if g('int_osc_freq')  is not None:
            cmd.append(f"OFQ{int(g('int_osc_freq'))},{g('int_osc_range') + 1}")
        if g('int_osc_level') is not None:
            cmd.append(f"OLV{int(g('int_osc_level'))},{g('int_osc_level_range')}")

        # Filter（離線接受但不報錯）
        if g('filter_freq_hz') is not None:
            cmd.append(f"FRQ{int(g('filter_freq_hz'))}")
        if g('bfr_range') is not None:
            cmd.append(f"BFR{int(g('bfr_range'))}")

        line = ";".join(cmd) or "—"
        self.log.write(line + "\n")
        print("[DUMMY   ]", line)

    def read_xyz(self):
        t = time.time()
        x = 1e-3 * math.sin(t)
        y = 1e-3 * math.cos(t)
        return x, y, 1.0

    def name(self):
        return "Dummy (Offline)"

