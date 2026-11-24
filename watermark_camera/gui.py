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
        QSplitter, QAbstractItemView, QTextEdit,
    )
    from PySide2.QtCore import Qt, QSize, QTimer
    from PySide2.QtGui import QPixmap, QImage, QFont, QColor
    QT = "PySide2"
except ImportError:
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
        QPushButton, QLabel, QLineEdit, QListWidget, QListWidgetItem, QCheckBox,
        QComboBox, QFileDialog, QMessageBox, QGroupBox, QSpinBox, QProgressBar,
        QSplitter, QAbstractItemView, QTextEdit,
    )
    from PySide6.QtCore import Qt, QSize, QTimer
    from PySide6.QtGui import QPixmap, QImage, QFont, QColor
    QT = "PySide6"

from PIL import Image

try:
    import piexif
except ImportError:
    piexif = None

from .core import (
    EXTS, OUT_DIR, STYLES, POSITIONS, TEMPLATES, GPS_FORMATS,
    read_exif_info, render_watermark, ThumbnailCache,
)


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
        self.setWindowTitle("水印相机（桌面版）— 时间 / 经纬度 / 地点")
        self.resize(1180, 760)
        self._keys = {}        # normkey -> 原始 path（导入去重）
        self.records = {}      # path -> dict(dt, gps, place, exif)
        self.current = None
        self._loading = False  # 切图加载输入框期间屏蔽回写，防止空值覆盖已读出的数据
        self.thumb_cache = ThumbnailCache()  # 带内存上限的 LRU 缩略图缓存
        self.preview_timer = QTimer(self)          # 输入防抖：连续输入只渲染一次
        self.preview_timer.setSingleShot(True)
        self.preview_timer.timeout.connect(self.refresh_preview)
        self.build_ui()

    def build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # 顶部工具条
        bar = QHBoxLayout()
        self.btn_files = QPushButton("选择照片…")
        self.btn_dir = QPushButton("选择文件夹…")
        self.btn_clear = QPushButton("清空列表")
        for b in (self.btn_files, self.btn_dir, self.btn_clear):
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

    # ---- 数据操作 ----
    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择照片（可多选）", "", "图片 (*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp)")
        if paths:
            self.add_paths(paths)

    def choose_dir(self):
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

    def add_paths(self, paths):
        added = 0
        for p in paths:
            # 去重键用 normcase：Windows 上 'A.JPG' 与 'a.jpg' 是同一文件
            k = _normkey(p)
            if k in self._keys:
                continue
            self._keys[k] = p
            dt, gps, place, exif = read_exif_info(p)
            self.records[p] = dict(dt=dt, gps=gps, place=place, exif=exif)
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
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i, (p, r) in enumerate(self.records.items(), 1):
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
            QApplication.restoreOverrideCursor()

        self.refresh_preview()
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
