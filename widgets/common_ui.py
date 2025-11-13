from PyQt5 import QtCore

class MinStepHint(QtCore.QObject):
    """
    統一更新 'Δλ≈… nm' 的小幫手：
    1) 優先用 mapper 的局部斜率（若有）
    2) 後備：理論值 nm/rev ÷ counts/rev
    3) 再後備：driver 的 nm_per_idx()
    """
    def __init__(self, motor, mapper, label, parent=None):
        super().__init__(parent)
        self.motor  = motor
        self.mapper = mapper
        self.label  = label
        self.update()

    def update(self):
        nm = self._calc_nm_per_idx()
        if nm is None or not (nm > 0):
            self.label.setText("Δλ≈—")
        else:
            self.label.setText(f"Δλ≈{nm:.4g} nm")

    def _calc_nm_per_idx(self):
        idx = getattr(self.motor, "position", None)
        if self.mapper is not None and getattr(self.mapper, "loaded", False) and idx is not None:
            fn = getattr(self.mapper, "nm_per_idx_at", None)
            if callable(fn):
                try:
                    v = float(fn(int(idx)))
                    if v > 0:
                        return v
                except Exception:
                    pass
        nmr  = float(getattr(self.motor, "nm_per_rev", 0.0) or 0.0)
        crev = float(getattr(self.motor, "c_rev", 0.0) or 0.0)
        if nmr > 0 and crev > 0:
            return nmr / crev
        f = getattr(self.motor, "nm_per_idx", None)
        if callable(f):
            try:
                v = float(f())
                return v if v > 0 else None
            except Exception:
                return None
        return None
