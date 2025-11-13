# utils/dependencies.py
# -*- coding: utf-8 -*-
import sys
import os

# ---------------------- 依賴檢查 ----------------------
def ensure_dependencies():
    """在開發階段檢查 / 自動安裝必要套件；打包成 .exe 時略過。"""
    if getattr(sys, "frozen", False):
        return

    import importlib.util, subprocess
    REQUIRED = ["PyQt5", "pyvisa", "serial", "matplotlib"]
    missing = [m for m in REQUIRED if importlib.util.find_spec(m) is None]
    if missing:
        print("缺少套件，正在安裝：", ", ".join(missing))
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])
            print("✅ 安裝完成，請重新執行程式。")
        except subprocess.CalledProcessError:
            print("❌ 自動安裝失敗，請手動 pip install →", ", ".join(missing))
        sys.exit(1)


def boot(offline: bool = False) -> None:
    """應用程式啟動入口：先建 QApplication，再載入主視窗。"""
    ensure_dependencies()

    # 這兩個屬性要在 QApplication 建立「之前」設定
    from PyQt5 import QtCore, QtGui, QtWidgets
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)

    # 先建 QApplication
    app = QtWidgets.QApplication(sys.argv)

    # QSettings 命名空間（依你的專案規則）
    QtCore.QCoreApplication.setOrganizationName("TRLab")
    QtCore.QCoreApplication.setApplicationName("ThermoreflectanceGUI")
    QtCore.QCoreApplication.setOrganizationDomain("trlab.local")

    # 字體/外觀（可選：若無 qdarkstyle 也不會報錯）
    try:
        font = QtGui.QFont("Consolas", 14)
        font.setStyleStrategy(QtGui.QFont.PreferAntialias)
        QtWidgets.QApplication.setFont(font)
    except Exception:
        pass
    try:
        import qdarkstyle  # 可選
        app.setStyleSheet(qdarkstyle.load_stylesheet_pyqt5())
    except Exception:
        pass

    # ★ 核心修正：QApplication 之後才 import 主視窗，避免頂層建 QWidget
    from views.main_window import MultiTabMainWindow

    win = MultiTabMainWindow(offline=offline)
    win.resize(1200, 800)
    win.show()

    # 讓 Ctrl+C 能中斷（開發時友善）
    try:
        import signal
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    except Exception:
        pass

    # 進入事件迴圈（PyQt5 用 exec_）
    sys.exit(app.exec_())


# ---------------------- CLI Entry ----------------------
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="HeatMod GUI")
    parser.add_argument("--offline", action="store_true", help="強制離線 Dummy 模式")
    args = parser.parse_args()
    boot(offline=args.offline)
