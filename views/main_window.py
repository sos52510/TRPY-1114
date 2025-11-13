import sys
from PyQt5 import QtCore, QtWidgets
from PyQt5 import QtGui
from drivers.motor import MotorArduino
from drivers.lockin import LockInNF5610B, LockInSR7265, LockInDummy, create_lockin
from models.mapper import Mapper
from widgets.calibration_widget import CalibrationWidget
from widgets.experiment_widget import ExperimentWidget
from widgets.live_plot_widget import LivePlotWidget
from widgets.lockin_param_widget import LockInParamWidget
from widgets.temp_control_widget import TempControlWidget
from widgets.ndf_widget import NDFWidget

##################################################
# 1. Lock-in 抽象層
def show_fatal(title: str, msg: str):
    box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Critical, title, msg)
    box.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint)      # 永遠置頂
    box.setWindowModality(QtCore.Qt.ApplicationModal)      # 阻塞主執行緒
    box.exec_()
    sys.exit(1)

def show_fatal_lockin(title: str, msg: str):
    box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Critical, title, msg)
    box.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint)      # 永遠置頂
    box.setWindowModality(QtCore.Qt.ApplicationModal)      # 阻塞主執行緒
    box.exec_()
    
class LockinSelectDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("選擇 Lock-in")
        # 字大一點
        f = self.font()
        f.setPointSize(f.pointSize() + 4)
        self.setFont(f)

        form = QtWidgets.QFormLayout(self)
        self.cmb_model = QtWidgets.QComboBox()
        self.cmb_model.addItems(["5610B", "7265"])
        form.addRow("型號", self.cmb_model)

        btns = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)

    def values(self):
        return self.cmb_model.currentText()


class MultiTabMainWindow(QtWidgets.QMainWindow):
    def __init__(self, offline=False):
        super().__init__()
        self.setWindowTitle("Thermoreflectance GUI")
        self.statusBar().showMessage("Initializing…")
        
        self.mapper = Mapper()
        try:
            self.motor = MotorArduino()
        except Exception as e:  # noqa: broad-except
            show_fatal("Motor Error", str(e))

        dlg = LockinSelectDialog(self)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            selected_model = dlg.values()
        else:
            selected_model = "Dummy"

        # 依型號帶預設位址
        resource = {"5610B": "GPIB0::2::INSTR", "7265": "GPIB0::23::INSTR"}.get(selected_model, "")
        ok_model = "Dummy"
        try:
            self.lockin = create_lockin(selected_model, resource)
            # 嚴格 ID 檢查
            ident_ok = False
            if selected_model == "5610B":
                ident_ok = hasattr(self.lockin, "identify_ok") and self.lockin.identify_ok()
            elif selected_model == "7265":
                ident_ok = hasattr(self.lockin, "identify_ok") and self.lockin.identify_ok()

            if ident_ok:
                ok_model = selected_model
            else:
                raise RuntimeError("ID check failed")
        except Exception as e:
            # 僅提示「位址可能不是預設」
            QtWidgets.QMessageBox.warning(
                self,
                "Lock-in 連線失敗",
                f"{selected_model} 未連線成功。\n"
                f"預設 GPIB 位址：5610B = 2、7265 = 23。\n"
                f"請確認儀器位址後，在 Lock-in 分頁重新連線。"
            )
            self.lockin = LockInDummy()
            ok_model = "Dummy"
            
        tabs = QtWidgets.QTabWidget()
        self.tabs = tabs
        self.mapper = Mapper()
        live_tab = LivePlotWidget()
        ctrl_tab = ExperimentWidget(self.lockin, live_tab, tabs, self.motor, self.mapper)
        cal_tab = CalibrationWidget(self.motor, self.mapper)
        cal_tab.cal_loaded.connect(ctrl_tab.set_calibration)
        self.live_widget = live_tab
        self.experiment_widget = ctrl_tab
        tabs.addTab(ctrl_tab, "Scan control")
        tabs.addTab(live_tab, "Real-time plot")   
        tabs.addTab(cal_tab, "Motor calibration")
        # ---- 新增溫控頁（常駐，未連線時 body 全灰）----
        self.temp_widget = TempControlWidget()
        tabs.addTab(self.temp_widget, "Temperature control")

        # 連到你的掃描頁（自動序列才會用到）
        # 假設控制頁變數叫 ctrl_tab（ExperimentWidget 實例）
        self.temp_widget.requestStartScan.connect(ctrl_tab.start_scan)

        # 告知溫控頁「掃描已完成」，自動序列才會繼續
        # 假設 ExperimentWidget 有 scan_finished 訊號（你之前有用過）
        try:
            ctrl_tab.scan_finished.connect(self.temp_widget.notify_scan_finished)
        except Exception:
            pass

        # 溫控狀態列更新（只有 identify_ok 成功才會 ok=True）
        def _on_temp_conn(ok: bool, model: str, resource: str):
            msg = f"Temp: Online({model} @ {resource})" if ok else "Temp: Offline"
            self.statusBar().showMessage(msg, 5000)

        self.temp_widget.connectedChanged.connect(_on_temp_conn)
        
        self.experiment_widget.set_lockin(self.lockin)
        self.setCentralWidget(tabs)
        
        # Lock-in 分頁：用「使用者選的型號」決定顯示哪一頁
        self.lockin_widget = LockInParamWidget(self.lockin)
        self.lockin_widget.set_lockin(self.lockin, selected_model, resource)  # ← 用 selected_model
        tabs.addTab(self.lockin_widget, "Lock-in Parameter configuration")

        #NDF控制頁面
        ndf_tab = NDFWidget(self.motor)
        self.ndf_panel = ndf_tab
        self.tabs.addTab(ndf_tab, "NDF control")

        # Reconnect 事件：搬到 class 方法（已修正）
        self.lockin_widget.reconnectRequested.connect(self._on_reconnect_lockin)

        self.offline = isinstance(self.lockin, LockInDummy)
        self.statusBar().showMessage(f"Lock-in: {ok_model} ({self.lockin.name()})")
        
        live_tab.btn_stop.clicked.connect(ctrl_tab.stop_scan)
        # 建立“空白鍵”應用層快捷鍵
        self.shortcut_stop = QtWidgets.QShortcut(QtGui.QKeySequence("Space"), self)
        self.shortcut_stop.setContext(QtCore.Qt.ApplicationShortcut)   # 全域作用
        self.shortcut_stop.activated.connect(ctrl_tab.stop_scan)       # 直接叫控制頁函式
        self.shortcut_stop.setEnabled(False)      # 預設關閉

    def _on_reconnect_lockin(self, model: str, resource: str):
        # 若沒填 resource，就用預設位址
        if not resource:
            resource = "GPIB0::2::INSTR" if model.upper() == "5610B" else \
                       "GPIB0::23::INSTR" if model.upper() == "7265" else ""

        ok = False
        try:
            lk = create_lockin(model, resource)
            # 嚴格身分確認
            ident_ok = hasattr(lk, "identify_ok") and lk.identify_ok()
            if ident_ok:
                self.lockin = lk
                ok = True
        except Exception:
            ok = False

        # 更新 UI：只有成功才改狀態列與彈窗
        if ok:
            self.lockin_widget.set_lockin(self.lockin, model, resource)
            self.experiment_widget.set_lockin(self.lockin)
            self.statusBar().showMessage(f"Lock-in: {model} ({self.lockin.name()})")
            QtWidgets.QMessageBox.information(self, "Lock-in", "連接成功")
        else:
            self.lockin = LockInDummy()
            self.lockin_widget.set_lockin(self.lockin, model, resource)  # 仍顯示對應分頁，但處於「未連線」狀態
            self.experiment_widget.set_lockin(self.lockin)
            QtWidgets.QMessageBox.warning(
                self, "Lock-in 連線失敗",
                "連線或身分確認失敗。請確認 GPIB 位址（5610B=2 / 7265=23）後再試。"
            )

    def stop_all_threads(self):
        """Gracefully stop any running worker threads."""
        for name in ("scan_thread", "jog_thread", "check_thread"):
            th = getattr(self, name, None)
            if th and th.isRunning():
                th.requestInterruption()
                th.quit()
                th.wait()

    def closeEvent(self, event):  # noqa: D401
        """Cleanup resources on window close."""
        try:
            self.stop_all_threads()
        finally:
            if hasattr(self, "motor"):
                try:
                    self.motor.close()
                except Exception:
                    pass
            event.accept()

    def _on_model_change(self, _i):
        text = self.cmb_model.currentText()
        try:
            if text == "5610B":
                self.lockin = LockInNF5610B(resource="GPIB0::2::INSTR")  # ← 調整位址
            elif text == "7265":
                self.lockin = LockInSR7265(resource="GPIB0::23::INSTR")    # ← 調整位址
            else:
                self.lockin = LockInDummy()
            self.offline = isinstance(self.lockin, LockInDummy)
            self.statusBar().showMessage(f"Lock-in: {'Online' if not self.offline else 'Offline'} ({self.lockin.name()})")
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Lock-in 切換失敗", str(e))
            self.lockin = LockInDummy()
            self.cmb_model.setCurrentIndex(2)

        # 通知子頁（假設你有 self.lockin_widget / self.experiment_widget）
        try:
            self.lockin_widget.set_lockin(self.lockin)        # 讓參數頁換對象並灰/亮控件
        except Exception:
            pass
        try:
            self.experiment_widget.set_lockin(self.lockin)    # 讓掃描頁用新對象
        except Exception:
            pass
