# -*- coding: utf-8 -*-
"""水印相机（桌面版）— GUI 层：PySide2(Qt5) 优先（Win7 兼容），PySide6 兜底。

只负责窗口与交互；所有核心逻辑（EXIF / 文本 / 渲染）都在 core.py，
可在无显示器的 CI 环境中独立测试。
"""
import os
import sys

try:
    from PySide2.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
        QPushButton, QLabel, QLineEdit, QListWidget, QListWidgetItem, QCheckBox,
        QComboBox, QFileDialog, QMessageBox, QGroupBox, QSpinBox, QProgressBar,
        QSplitter, QAbstractItemView, QTextEdit, QMenu, QAction,
    )
    from PySide2.QtCore import Qt, QSize, QTimer
    from PySide2.QtGui import QPixmap, QImage, QFont, QColor
    QT = "PySide2"
except ImportError:
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
        QPushButton, QLabel, QLineEdit, QListWidget, QListWidgetItem, QCheckBox,
        QComboBox, QFileDialog, QMessageBox, QGroupBox, QSpinBox, QProgressBar,
        QSplitter, QAbstractItemView, QTextEdit, QMenu,
    )
    from PySide6.QtCore import Qt, QSize, QTimer
    from PySide6.QtGui import QPixmap, QImage, QFont, QColor, QAction
    QT = "PySide6"

from PIL import Image

try:
    import piexif
except ImportError:
    piexif = None

from .core import (
    EXTS, OUT_DIR, STYLES, POSITIONS, TEMPLATES, GPS_FORMATS,
    read_exif_info, render_watermark, ThumbnailCache,
    load_places, save_places, default_places_path,
)
from .geo import coord_to_place, search_places, search_deep, is_available as geo_available

try:
    import json
except ImportError:
    json = None


# ---- 版权与制作者信息 ----
APP_NAME = "水印相机（桌面版）"
APP_VERSION = "1.0.0"
APP_AUTHOR = "greister"
APP_COPYRIGHT = "Copyright (c) 2026 greister"
APP_LICENSE = "MIT License"


def _settings_path():
    import os
    import sys
    if hasattr(sys, "frozen"):
        return os.path.join(os.path.dirname(sys.executable), "watermark_settings.json")
    import os
    return os.path.join(os.path.expanduser("~"), ".watermark_camera_settings.json")


def load_settings():
    """读取上次的界面设置（模板/配色/位置/经纬度格式/字号/输出目录）。"""
    try:
        with open(_settings_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(d):
    try:
        tmp = _settings_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _settings_path())
    except Exception:
        pass  # 设置保存失败不影响主流程


def _normkey(path):
    """路径去重键：Windows 大小写不敏感，'A.JPG' 与 'a.jpg' 应视为同一文件。"""
    return os.path.normcase(os.path.abspath(path))


def pil_to_qpixmap(img, max_w=560, max_h=420):
    img = img.copy()
    img.thumbnail((max_w, max_h), Image.LANCZOS)
    w, h = img.size
    # 关键修复：QImage(data,...) 借用外部内存，若直接传 img.tobytes() 临时对象，
    # 该 bytes 在表达式结束后立即被回收 → 像素数据失效 → PySide2 打包版白屏。
    # 必须先用局部变量持有 bytes，再构造 QImage，最后 copy 成独立像素。
    if img.mode == "RGB":
        data = img.tobytes()
        q = QImage(data, w, h, 3 * w, QImage.Format_RGB888)
    else:
        img = img.convert("RGBA")
        data = img.tobytes()
        q = QImage(data, w, h, 4 * w, QImage.Format_RGBA8888)
    pm = QPixmap.fromImage(q.copy())  # copy 成独立像素，脱离 data
    return pm


# ---------- 主窗口 ----------
class WatermarkApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("%s v%s — 时间 / 经纬度 / 地点" % (APP_NAME, APP_VERSION))
        self.resize(1180, 760)
        self._keys = {}        # normkey -> 原始 path（导入去重）
        self.records = {}      # path -> dict(dt, gps, place, exif)
        self.current = None
        self._loading = False  # 切图加载输入框期间屏蔽回写，防止空值覆盖已读出的数据
        self._burning = False  # 烧录进行中：禁止导入/清空/删除（防止边遍历边改字典崩溃）
        self.thumb_cache = ThumbnailCache()  # 带内存上限的 LRU 缩略图缓存
        self.preview_timer = QTimer(self)          # 输入防抖：连续输入只渲染一次
        self.preview_timer.setSingleShot(True)
        self.preview_timer.timeout.connect(self.refresh_preview)
        self.build_ui()
        self.restore_settings()

    def restore_settings(self):
        """启动时恢复上次的模板/配色/位置/经纬度格式/字号。"""
        s = load_settings()
        try:
            if s.get("tpl") in TEMPLATES:
                self.cb_tpl.setCurrentText(s["tpl"])
            if s.get("style") in STYLES:
                self.cb_style.setCurrentText(s["style"])
            if s.get("pos") in POSITIONS:
                self.cb_pos.setCurrentText(s["pos"])
            if s.get("gps_fmt") in GPS_FORMATS:
                self.cb_gps.setCurrentText(s["gps_fmt"])
            if isinstance(s.get("size"), int):
                self.sp_size.setValue(max(16, min(96, s["size"])))
        except Exception:
            pass

    def persist_settings(self):
        """记住当前界面设置（关窗/烧录时调用）。"""
        save_settings({
            "tpl": self.cb_tpl.currentText(),
            "style": self.cb_style.currentText(),
            "pos": self.cb_pos.currentText(),
            "gps_fmt": self.cb_gps.currentText(),
            "size": self.sp_size.value(),
        })

    def closeEvent(self, event):
        self.persist_settings()
        super().closeEvent(event)

    def build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # 顶部工具条
        bar = QHBoxLayout()
        self.btn_files = QPushButton("选择照片…")
        self.btn_dir = QPushButton("选择文件夹…")
        self.btn_clear = QPushButton("清空列表")
        self.btn_about = QPushButton("关于")
        self.btn_about.clicked.connect(self.show_about)
        for b in (self.btn_files, self.btn_dir, self.btn_clear, self.btn_about):
            bar.addWidget(b)
        bar.addStretch(1)
        self.lbl_count = QLabel("尚未选择照片")
        bar.addWidget(self.lbl_count)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        # 左侧列表
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.addWidget(QLabel("照片列表（单击可编辑右侧）"))
        self.list_widget = QListWidget()
        self.list_widget.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list_widget.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list_widget.customContextMenuRequested.connect(self.show_list_menu)
        self.list_widget.currentItemChanged.connect(self.on_select)
        lv.addWidget(self.list_widget)
        splitter.addWidget(left)

        # 中间预览
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.addWidget(QLabel("实时预览（水印相机效果）"))
        self.preview = QLabel("选择照片后显示预览")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(560, 420)
        self.preview.setStyleSheet("QLabel{background:#20232a;color:#9aa0aa;border-radius:6px;}")
        mv.addWidget(self.preview, 1)
        splitter.addWidget(mid)

        # 右侧编辑 + 样式
        right = QWidget()
        rv = QVBoxLayout(right)

        gb = QGroupBox("水印内容（可手动修改）")
        form = QGridLayout(gb)
        self.ed_dt = QLineEdit(); self.ed_dt.setPlaceholderText("拍摄时间，如 2026-11-24 10:15:30")
        self.ed_gps = QLineEdit(); self.ed_gps.setPlaceholderText("经纬度，如 39.904200, 116.407400")
        self.ed_place = QLineEdit(); self.ed_place.setPlaceholderText("地点，如 北京市东城区王府井大街")
        for e in (self.ed_dt, self.ed_gps, self.ed_place):
            e.textChanged.connect(self.on_field_changed)
        rows = [("拍摄时间", self.ed_dt, "时间→全部"),
                ("经纬度", self.ed_gps, "经纬度→全部"),
                ("地点", self.ed_place, "地点→全部")]
        for i, (label, edit, btn_text) in enumerate(rows):
            form.addWidget(QLabel(label), i, 0)
            form.addWidget(edit, i, 1)
            b = QPushButton(btn_text)
            b.clicked.connect(lambda _, e=edit: self.apply_all(e))
            form.addWidget(b, i, 2)
        # 常用地址：下拉引用 + 存为常用（地点+坐标成对保存、成对引用）
        form.addWidget(QLabel("经纬度"), 3, 0)
        geo_row = QHBoxLayout()
        self.btn_geo = QPushButton("坐标→地名")
        self.btn_geo.setToolTip("用当前经纬度离线反查省/市/区县名（全国 2891 区县，无需联网）")
        self.btn_geo.setEnabled(geo_available())
        self.btn_geo.clicked.connect(self.fill_place_from_gps)
        geo_row.addWidget(self.btn_geo)
        self.btn_place_search = QPushButton("地名→坐标")
        self.btn_place_search.setToolTip("输入地名关键词搜索，选中后自动填入经纬度和地点（离线）")
        self.btn_place_search.setEnabled(geo_available())
        self.btn_place_search.clicked.connect(self.open_place_search)
        geo_row.addWidget(self.btn_place_search)
        self.chk_auto_geo = QCheckBox("导入时自动")
        self.chk_auto_geo.setToolTip("导入照片后：地点为空且经纬度有效时，自动反查地名填入")
        geo_row.addWidget(self.chk_auto_geo)
        geo_row.addStretch(1)
        form.addLayout(geo_row, 3, 1, 1, 2)
        # 常用地址：下拉引用 + 存为常用（地点+坐标成对保存、成对引用）
        form.addWidget(QLabel("常用地址"), 4, 0)
        place_row = QHBoxLayout()
        self.cb_places = QComboBox()
        self.reload_places()
        self.cb_places.activated.connect(self.on_pick_place)
        place_row.addWidget(self.cb_places, 1)
        self.btn_place_save = QPushButton("存为常用")
        self.btn_place_save.clicked.connect(self.save_current_place)
        place_row.addWidget(self.btn_place_save)
        self.btn_place_del = QPushButton("删除")
        self.btn_place_del.clicked.connect(self.delete_place)
        place_row.addWidget(self.btn_place_del)
        form.addLayout(place_row, 4, 1, 1, 2)
        rv.addWidget(gb)

        gs = QGroupBox("水印样式（模仿水印相机 App）")
        st = QGridLayout(gs)
        self.cb_tpl = QComboBox(); self.cb_tpl.addItems(list(TEMPLATES.keys()))
        self.cb_style = QComboBox(); self.cb_style.addItems(list(STYLES.keys()))
        self.cb_pos = QComboBox(); self.cb_pos.addItems(POSITIONS)
        self.cb_gps = QComboBox(); self.cb_gps.addItems(GPS_FORMATS)
        self.sp_size = QSpinBox(); self.sp_size.setRange(16, 96); self.sp_size.setValue(40)
        for w in (self.cb_tpl, self.cb_style, self.cb_pos, self.cb_gps, self.sp_size):
            w.setSizePolicy(w.sizePolicy().horizontalPolicy(), w.sizePolicy().verticalPolicy())
        self.cb_tpl.currentTextChanged.connect(self.on_style_changed)
        self.cb_style.currentTextChanged.connect(self.on_style_changed)
        self.cb_pos.currentTextChanged.connect(self.on_style_changed)
        self.cb_gps.currentTextChanged.connect(self.on_style_changed)
        self.sp_size.valueChanged.connect(self.on_style_changed)
        st.addWidget(QLabel("格式模板"), 0, 0); st.addWidget(self.cb_tpl, 0, 1)
        st.addWidget(QLabel("经纬度"), 1, 0); st.addWidget(self.cb_gps, 1, 1)
        st.addWidget(QLabel("配色"), 2, 0); st.addWidget(self.cb_style, 2, 1)
        st.addWidget(QLabel("位置"), 3, 0); st.addWidget(self.cb_pos, 3, 1)
        st.addWidget(QLabel("字号"), 4, 0); st.addWidget(self.sp_size, 4, 1)
        rv.addWidget(gs)

        # 输出到独立文件夹（不覆写原图）
        go = QGroupBox("输出位置（原图不动，另存到专门文件夹）")
        og = QGridLayout(go)
        self.ed_out = QLineEdit()
        self.ed_out.setPlaceholderText("留空则自动用：第一张照片所在目录\\已加水印")
        self.btn_out = QPushButton("选择…")
        self.btn_open = QPushButton("打开")
        self.btn_out.clicked.connect(self.choose_out_dir)
        self.btn_open.clicked.connect(self.open_out_dir)
        og.addWidget(self.ed_out, 0, 0, 1, 1)
        og.addWidget(self.btn_out, 0, 1)
        og.addWidget(self.btn_open, 0, 2)
        rv.addWidget(go)
        rv.addStretch(1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 2); splitter.setStretchFactor(1, 5); splitter.setStretchFactor(2, 3)

        # 底部
        bot = QHBoxLayout()
        self.btn_run = QPushButton("开始烧录（另存到输出文件夹）")
        self.btn_run.setStyleSheet("QPushButton{background:#1e7e34;color:white;font-weight:bold;padding:8px;}")
        self.progress = QProgressBar()
        self.lbl_status = QLabel("")
        bot.addWidget(self.btn_run); bot.addWidget(self.progress, 1); bot.addWidget(self.lbl_status)
        root.addLayout(bot)

        self.btn_files.clicked.connect(self.choose_files)
        self.btn_dir.clicked.connect(self.choose_dir)
        self.btn_clear.clicked.connect(self.clear_all)
        self.btn_run.clicked.connect(self.run)

    # ---- 关于 / 版权 ----
    def show_about(self):
        """显示版权、制作者、许可证、技术栈与致谢。"""
        text = (
            "<h2>水印相机（桌面版）</h2>"
            "<p>版本：<b>%s</b>　　制作者：<b>%s</b></p>"
            "<p>%s</p>"
            "<p>许可证：<b>%s</b>，可自由使用、修改与分发，请保留版权声明。</p>"
            "<hr>"
            "<p><b>功能</b>：照片 EXIF 拍摄时间 / GPS 经纬度 / 地点水印烧录；"
            "坐标↔地名离线互查（省 / 市 / 区县 / 乡镇 / 村五级，62 万地名）；"
            "常用地址库；批量烧录，原图字节完全不变。</p>"
            "<p><b>技术栈</b>：Python 3.8+ / PySide2(Qt5) / Pillow / piexif；"
            "Win7 兼容，完全离线，不联网、不上传。</p>"
            "<p><b>数据来源</b>：PyGeoCN（区县边界）、国家统计局 2023 行政区划代码"
            "（乡镇街道 / 村社区）。</p>"
            "<p><b>开源地址</b>：GitHub（greister/watermark-camera）· MIT License</p>"
        ) % (APP_VERSION, APP_AUTHOR, APP_COPYRIGHT, APP_LICENSE)
        QMessageBox.about(self, "关于 水印相机", text)

    # ---- 数据操作 ----
    def choose_files(self):
        if self._burning:
            QMessageBox.information(self, "请稍候", "正在烧录，完成后才能继续添加。")
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择照片（可多选）", "", "图片 (*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp)")
        if paths:
            self.add_paths(paths)

    # ---- 照片列表右键菜单 ----
    def show_list_menu(self, pos):
        """照片列表右键菜单：从列表移除 / 打开所在文件夹 / 查看文件信息。"""
        item = self.list_widget.itemAt(pos)
        menu = QMenu(self)
        if item is not None:
            p = item.data(Qt.UserRole)
            act_remove = menu.addAction("从列表移除")
            act_open = menu.addAction("打开所在文件夹")
            act_info = menu.addAction("文件信息")
        else:
            p = None
            act_remove = act_open = act_info = None
        act_add = menu.addAction("添加照片…")
        act_clear = menu.addAction("清空列表")
        chosen = menu.exec_(self.list_widget.mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_remove:
            self.remove_current()
        elif chosen is act_open and p:
            self.open_in_explorer(p)
        elif chosen is act_info and p:
            self.show_file_info(p)
        elif chosen is act_add:
            self.choose_files()
        elif chosen is act_clear:
            self.clear_all()

    def remove_current(self):
        """从列表移除当前照片（不动硬盘上的文件）。"""
        if self._burning:
            QMessageBox.information(self, "请稍候", "正在烧录，完成后才能移除。")
            return
        row = self.list_widget.currentRow()
        if row < 0:
            return
        item = self.list_widget.takeItem(row)  # 从列表移除
        p = item.data(Qt.UserRole)
        self._keys.pop(_normkey(p), None)
        self.records.pop(p, None)
        self.thumb_cache._store.pop(p, None)  # 连缓存一起清
        # 重新选中相邻项，让编辑框立即切过去
        row = min(row, self.list_widget.count() - 1)
        self.list_widget.setCurrentRow(max(row, 0))
        self.lbl_count.setText("共 %d 张" % len(self.records))
        if not self.records:
            self.current = None
            self.preview.setText("选择照片后显示预览")
            self.lbl_count.setText("尚未选择照片")

    def open_in_explorer(self, path):
        """在资源管理器中定位该照片。"""
        try:
            if hasattr(os, "startfile"):
                import subprocess
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                import subprocess
                subprocess.Popen(["xdg-open", os.path.dirname(path)])
        except Exception as e:
            QMessageBox.warning(self, "无法打开", "打开失败：%s" % e)

    def show_file_info(self, path):
        """弹出照片文件信息：路径 / 大小 / 修改时间 / 读取到的 EXIF。"""
        try:
            size = os.path.getsize(path)
            mtime = os.path.getmtime(path)
            import datetime as _dt
            mtime_s = _dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
        except OSError:
            QMessageBox.warning(self, "无法读取", "读取文件信息失败：%s" % path)
            return
        r = self.records.get(path, {})
        size_h = "%.1f MB" % (size / 1048576.0) if size >= 1048576 else "%.0f KB" % (size / 1024.0)
        msg = ("文件：%s\n大小：%s\n修改时间：%s\n\n拍摄时间：%s\n经纬度：%s\n地点：%s"
               % (path, size_h, mtime_s, r.get("dt", ""), r.get("gps", ""), r.get("place", "")))
        QMessageBox.information(self, "文件信息", msg)

    def choose_dir(self):
        if self._burning:
            QMessageBox.information(self, "请稍候", "正在烧录，完成后才能继续添加。")
            return
        d = QFileDialog.getExistingDirectory(self, "选择照片文件夹")
        if not d:
            return
        try:
            names = sorted(os.listdir(d))
        except OSError as e:
            QMessageBox.warning(self, "无法读取文件夹", "读取失败：%s" % e)
            return
        paths = [os.path.join(d, n) for n in names
                 if n.lower().endswith(EXTS) and not n.startswith("_")]
        self.add_paths(paths)

    # ---- 输出目录 ----
    def default_out_dir(self):
        """默认输出目录：第一张照片所在文件夹下的「已加水印」。"""
        if not self.records:
            return ""
        first = next(iter(self.records))
        return os.path.join(os.path.dirname(first), OUT_DIR)

    def get_out_dir(self):
        d = self.ed_out.text().strip() or self.default_out_dir()
        return d

    def choose_out_dir(self):
        start = self.get_out_dir() or ""
        d = QFileDialog.getExistingDirectory(self, "选择输出文件夹", start)
        if d:
            self.ed_out.setText(d)

    def open_out_dir(self):
        d = self.get_out_dir()
        if not d:
            QMessageBox.information(self, "提示", "请先选择照片")
            return
        try:
            os.makedirs(d, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(d)
            else:
                import subprocess
                subprocess.Popen(["xdg-open", d])
        except Exception as e:
            QMessageBox.warning(self, "无法打开", "打开失败：%s" % e)

    # ---- 坐标→地名（离线） ----
    def fill_place_from_gps(self):
        """把当前经纬度反查成省/市/区县，填入地点框（可再手动改）。"""
        gps = self.ed_gps.text().strip()
        if not gps:
            QMessageBox.information(self, "提示", "当前经纬度为空，无法反查地名。")
            return
        place = coord_to_place(gps)
        if not place:
            QMessageBox.information(self, "未找到",
                                    "这个经纬度不在地名库范围内（境外/海域，或坐标无效）。")
            return
        self.ed_place.setText(place)
        self.lbl_status.setText("已反查地名：%s" % place)

    # ---- 地名→坐标（离线搜索弹窗） ----
    def open_place_search(self):
        """弹窗搜地名：输入关键词 → 候选列表 → 双击/确定 填入经纬度+地点。"""
        if not geo_available():
            QMessageBox.information(self, "提示", "地名库不可用。")
            return
        if QT == "PySide2":
            from PySide2.QtWidgets import QDialog, QDialogButtonBox, QLineEdit as QLineEdit2
        else:
            from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLineEdit as QLineEdit2

        dlg = QDialog(self)
        dlg.setWindowTitle("地名→坐标（省/市/区县/乡镇/村 全库模糊搜索）")
        dlg.resize(560, 480)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("输入任意一级行政区名或关键词（如「成都」「武侯」「簇桥」「多福巷」）："))
        edit = QLineEdit2(dlg)
        edit.setText(self.ed_place.text().strip())
        lay.addWidget(edit)
        lst = QListWidget(dlg)
        lay.addWidget(lst, 1)
        hint = QLabel("")
        hint.setStyleSheet("color:#888;")
        lay.addWidget(hint)
        btns = QDialogButtonBox()
        btns.addButton("填入", btns.AcceptRole)
        btns.addButton("取消", btns.RejectRole)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        results = []

        _LV = {"district": "区县", "street": "乡镇/街道", "village": "村/社区"}

        def do_search():
            nonlocal results
            q = edit.text().strip()
            results = search_deep(q, 30) if q else []
            lst.clear()
            for name, lat, lon, lv in results:
                lst.addItem("[%s] %s    (%.4f, %.4f)" % (_LV.get(lv, lv), name, lat, lon))
            if results:
                hint.setText("共 %d 条（坐标为该行政区中心点，乡镇/村继承上级），双击或选中后点「填入」" % len(results))
                lst.setCurrentRow(0)
            elif q:
                hint.setText("没找到「%s」，换个关键词试试（收录：2891 区县 / 4.1 万乡镇街道 / 62 万村社区）" % q)

        edit.textChanged.connect(lambda _t: do_search())
        edit.returnPressed.connect(lambda: lst.setFocus() if results else None)
        do_search()
        lst.itemDoubleClicked.connect(lambda _item: dlg.accept())
        if dlg.exec_() != QDialog.Accepted:
            return
        row = lst.currentRow()
        if row < 0 or row >= len(results):
            return
        name, lat, lon, _lv = results[row]
        self.ed_gps.setText("%.6f, %.6f" % (lat, lon))
        self.ed_place.setText(name)
        self.lbl_status.setText("已从地名填入坐标：%s" % name)


    def _auto_geo(self, r):
        """导入时：地点空 + 坐标有效 → 自动反查填入。"""
        if not self.chk_auto_geo.isChecked():
            return
        if r["place"] or not r["gps"]:
            return
        try:
            place = coord_to_place(r["gps"])
            if place:
                r["place"] = place
        except Exception:
            pass  # 反查失败不影响导入

    def add_paths(self, paths):
        if self._burning:  # 烧录期间禁止任何导入（防止遍历时数据被改）
            return 0
        added = 0
        for p in paths:
            # 去重键用 normcase：Windows 上 'A.JPG' 与 'a.jpg' 是同一文件
            k = _normkey(p)
            if k in self._keys:
                continue
            self._keys[k] = p
            dt, gps, place, exif = read_exif_info(p)
            r = dict(dt=dt, gps=gps, place=place, exif=exif)
            self._auto_geo(r)  # 可选：自动坐标→地名
            self.records[p] = r
            it = QListWidgetItem(os.path.basename(p))
            it.setData(Qt.UserRole, p)
            self.list_widget.addItem(it)
            added += 1
        self.lbl_count.setText("共 %d 张" % len(self.records))
        if added and not self.current:
            self.list_widget.setCurrentRow(0)
        if added and not self.ed_out.text().strip():
            self.ed_out.setText(self.default_out_dir())

    def clear_all(self):
        if self._burning:
            QMessageBox.information(self, "请稍候", "正在烧录，完成后才能清空。")
            return
        self.records.clear()
        self._keys.clear()
        self.thumb_cache.clear()
        self.list_widget.clear()
        self.current = None
        self.preview.setText("选择照片后显示预览")
        self.lbl_count.setText("尚未选择照片")
        self.ed_out.clear()

    def on_select(self, current, previous):
        self.save_current()          # 先保存上一张（此时 self.current 仍指向它）
        if current is None:
            return
        p = current.data(Qt.UserRole)
        self.current = p
        r = self.records.get(p)
        if not r:
            return
        # 关键：setText 会逐个触发 textChanged → save_current，此时另外两个框还是旧值/空值，
        # 会把刚读出的经纬度、地点覆盖成空。加载期间必须屏蔽回写。
        self._loading = True
        try:
            self.ed_dt.setText(r["dt"])
            self.ed_gps.setText(r["gps"])
            self.ed_place.setText(r["place"])
        finally:
            self._loading = False
        self.refresh_preview()

    def save_current(self):
        if getattr(self, "_loading", False):
            return
        if self.current in self.records:
            r = self.records[self.current]
            r["dt"] = self.ed_dt.text().strip()
            r["gps"] = self.ed_gps.text().strip()
            r["place"] = self.ed_place.text().strip()

    def on_field_changed(self, _=None):
        if getattr(self, "_loading", False):
            return
        self.save_current()
        self.preview_timer.start(180)  # 180ms 防抖，连续输入不反复重渲染

    def on_style_changed(self, _=None):
        self.refresh_preview()

    def apply_all(self, edit):
        v = edit.text().strip()
        self.save_current()
        for r in self.records.values():
            if edit is self.ed_dt:
                r["dt"] = v
            elif edit is self.ed_gps:
                r["gps"] = v
            else:
                r["place"] = v
        if self.current:
            r = self.records[self.current]
            edit.setText(r["dt"] if edit is self.ed_dt else
                         r["gps"] if edit is self.ed_gps else r["place"])
        self.refresh_preview()
        self.lbl_status.setText("已应用到全部 %d 张" % len(self.records))

    # ---- 常用地址（可引用的地点 + 坐标）----
    def reload_places(self):
        """从磁盘重读常用地址库，刷新下拉。"""
        self.places = load_places()
        self.cb_places.clear()
        if self.places:
            for name, _place, _gps in self.places:
                self.cb_places.addItem(name)
        else:
            self.cb_places.addItem("（暂无，点「存为常用」添加）")

    def on_pick_place(self, index):
        """下拉选中一条常用地址 → 地点、经纬度一起填入当前照片。"""
        if not self.places or not (0 <= index < len(self.places)):
            return
        name, place, gps = self.places[index]
        # 先填 GPS 再填地点：都触发 on_field_changed，save_current 只覆盖当前张
        self.ed_gps.setText(gps)
        self.ed_place.setText(place or name)
        self.lbl_status.setText("已引用常用地址：%s" % name)

    def save_current_place(self):
        """把当前 地点+经纬度 存为常用地址（名称自动取地点前 12 字）。"""
        place = self.ed_place.text().strip()
        gps = self.ed_gps.text().strip()
        if not place and not gps:
            QMessageBox.information(self, "提示", "地点和经纬度都是空的，没有可保存的内容。")
            return
        name = place[:12] if place else gps
        # 重名则覆盖更新
        self.places = [x for x in load_places() if x[0] != name]
        self.places.append((name, place, gps))
        self.places.sort(key=lambda x: x[0])
        try:
            save_places(self.places)
        except Exception as e:
            QMessageBox.warning(self, "保存失败", "写入常用地址库失败：%s" % e)
            return
        self.reload_places()
        # 选中刚存的那条
        idx = self.cb_places.findText(name)
        if idx >= 0:
            self.cb_places.setCurrentIndex(idx)
        self.lbl_status.setText("已存为常用地址：%s" % name)

    def delete_place(self):
        """删除选中的常用地址。"""
        idx = self.cb_places.currentIndex()
        if not self.places or not (0 <= idx < len(self.places)):
            QMessageBox.information(self, "提示", "没有可删除的常用地址。")
            return
        name = self.places[idx][0]
        del self.places[idx]
        try:
            save_places(self.places)
        except Exception as e:
            QMessageBox.warning(self, "删除失败", "写入常用地址库失败：%s" % e)
            return
        self.reload_places()
        self.lbl_status.setText("已删除常用地址：%s" % name)

    def get_thumb(self, path, max_side=1120):
        """取缩略图并缓存：draft 让 JPEG 解码时直接降采样，比全尺寸解码再缩放快很多。"""
        cached = self.thumb_cache.get(path)
        if cached is not None:
            return cached.copy()
        img = Image.open(path)
        try:
            img.draft("RGB", (max_side, max_side))  # JPEG 解码阶段降采样
        except Exception:
            pass
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.LANCZOS)
        self.thumb_cache.put(path, img.copy())
        return img.copy()

    def preview_image(self):
        if not self.current or self.current not in self.records:
            return None
        try:
            img = self.get_thumb(self.current)  # 缩略图上渲染，避免处理整张原图
            r = self.records[self.current]
            img = render_watermark(img, r["dt"], r["gps"], r["place"],
                                   self.cb_style.currentText(), self.cb_pos.currentText(),
                                   self.sp_size.value(), self.cb_tpl.currentText(),
                                   self.cb_gps.currentText())
            return img
        except Exception as e:
            self.lbl_status.setText("预览失败：%s" % e)
            return None

    def refresh_preview(self):
        img = self.preview_image()
        if img is None:
            return
        self.preview.setPixmap(pil_to_qpixmap(img))

    # ---- 烧录（另存到专门文件夹，原图不动）----
    def run(self):
        self.save_current()
        if not self.records:
            QMessageBox.warning(self, "提示", "请先选择照片")
            return
        out_dir = self.get_out_dir()
        if not out_dir:
            QMessageBox.warning(self, "提示", "请先设置输出文件夹")
            return
        src_dirs = {os.path.abspath(os.path.dirname(p)) for p in self.records}
        if os.path.abspath(out_dir) in src_dirs:
            QMessageBox.warning(self, "输出文件夹不安全",
                                "输出文件夹不能与照片所在文件夹相同，否则会覆盖原图。\n请另选一个文件夹。")
            return
        msg = ("即将烧录水印，共 %d 张，另存到：\n%s\n\n原图保持不动。确定继续吗？"
               % (len(self.records), out_dir))
        box = QMessageBox(QMessageBox.Question, "确认烧录", msg,
                          QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.Yes)
        if box.exec_() != QMessageBox.Yes:
            return

        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as e:
            QMessageBox.critical(self, "无法创建输出文件夹", "创建失败：%s" % e)
            return

        ok = fail = 0
        errors = []
        used_names = set()
        total = len(self.records)
        self.progress.setRange(0, total)
        self._burning = True        # 烧录期间禁止导入/清空/移除
        self.btn_run.setEnabled(False)
        self.btn_files.setEnabled(False)
        self.btn_dir.setEnabled(False)
        self.btn_clear.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            items = list(self.records.items())  # 快照：processEvents 期间列表可能被查看，遍历必须稳定
            for i, (p, r) in enumerate(items, 1):
                self.progress.setValue(i)
                self.lbl_status.setText("处理 %d/%d" % (i, total))
                QApplication.processEvents()
                tmp = None
                try:
                    img = Image.open(p)
                    orig_format = img.format or "JPEG"
                    out = render_watermark(img, r["dt"], r["gps"], r["place"],
                                           self.cb_style.currentText(), self.cb_pos.currentText(),
                                           self.sp_size.value(), self.cb_tpl.currentText(),
                                           self.cb_gps.currentText())
                    # 同一批次内重名（不同源文件夹的同名文件）自动加序号，避免互相覆盖
                    name = os.path.basename(p)
                    stem, ext = os.path.splitext(name)
                    cand, n = name, 1
                    while cand in used_names:
                        cand = "%s_%d%s" % (stem, n, ext)
                        n += 1
                    used_names.add(cand)
                    dst = os.path.join(out_dir, cand)
                    if os.path.abspath(dst) == os.path.abspath(p):
                        raise RuntimeError("目标与本文件相同，已跳过")
                    save_kwargs = {}
                    if orig_format.upper() in ("JPEG", "JPG"):
                        save_kwargs = dict(quality=95, subsampling=0)
                        if r.get("exif") and piexif:
                            try:
                                save_kwargs["exif"] = r["exif"]
                            except Exception:
                                pass
                    # 先写临时文件再原子替换，中途失败不会留下半个文件
                    tmp = dst + ".__wm_tmp__"
                    out.save(tmp, orig_format, **save_kwargs)
                    os.replace(tmp, dst)
                    tmp = None
                    ok += 1
                except Exception as e:
                    fail += 1
                    errors.append("%s: %s" % (os.path.basename(p), e))
                    if tmp is not None and os.path.exists(tmp):
                        try:
                            os.remove(tmp)  # 失败时清理半个临时文件，不残留
                        except OSError:
                            pass
        finally:
            self._burning = False
            self.btn_run.setEnabled(True)
            self.btn_files.setEnabled(True)
            self.btn_dir.setEnabled(True)
            self.btn_clear.setEnabled(True)
            QApplication.restoreOverrideCursor()

        self.refresh_preview()
        self.persist_settings()  # 烧录完成顺手记住本次设置
        detail = "成功烧录 %d 张，失败 %d 张。\n\n输出文件夹：\n%s\n\n原图未改动。" % (ok, fail, out_dir)
        if errors:
            detail += "\n\n失败明细：\n" + "\n".join(errors[:10])
        QMessageBox.information(self, "完成", detail)
        self.lbl_status.setText("完成：成功 %d / 失败 %d" % (ok, fail))


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei", 10))
    w = WatermarkApp()
    w.show()
    sys.exit(app.exec_())
