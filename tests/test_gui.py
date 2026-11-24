# -*- coding: utf-8 -*-
"""GUI 回归测试（offscreen 无头）：切图数据保留、去重、缓存、烧录全流程。

CI 上需要安装 PySide（ubuntu: apt 装 pyside2 较重，用 PySide6 即可；
Windows: pip install PySide6）。无 PySide 时全部跳过，不影响核心测试。
"""
import os

import pytest
from PIL import Image

import watermark_camera.gui as gui_mod

try:
    import PySide2  # noqa: F401
    pyside_ok = True
except ImportError:
    try:
        import PySide6  # noqa: F401
        pyside_ok = True
    except ImportError:
        pyside_ok = False

pytestmark = pytest.mark.skipif(
    not pyside_ok, reason="无 PySide2/PySide6，跳过 GUI 测试"
)


QApplication = gui_mod.QApplication


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def wnd(qapp):
    w = gui_mod.WatermarkApp()
    yield w
    w.close()


class FakeBox(object):
    """替身 QMessageBox：自动点 Yes，记录调用。"""
    Yes = 1
    No = 0
    Question = 1
    called = {"warn": 0, "info": 0}

    def __init__(self, *a, **k):
        pass

    def setDefaultButton(self, x):
        pass

    def exec_(self):
        return FakeBox.Yes

    @staticmethod
    def information(*a, **k):
        FakeBox.called["info"] += 1

    @staticmethod
    def warning(*a, **k):
        FakeBox.called["warn"] += 1

    @staticmethod
    def critical(*a, **k):
        pass


@pytest.fixture(autouse=True)
def fake_msgbox(monkeypatch):
    FakeBox.called = {"warn": 0, "info": 0}
    monkeypatch.setattr(gui_mod, "QMessageBox", FakeBox)


class TestGuiBasics:
    def test_add_and_count(self, wnd, photo_factory):
        ps = [photo_factory("a%d.jpg" % i) for i in range(3)]
        wnd.add_paths(ps)
        assert len(wnd.records) == 3

    def test_add_duplicate_ignored(self, wnd, photo_factory):
        p = photo_factory("dup.jpg")
        wnd.add_paths([p, p])
        assert len(wnd.records) == 1

    def test_add_case_insensitive_dup(self, wnd, photo_factory, tmp_path):
        # Windows 上仅大小写不同的路径是同一文件：不得重复导入
        if os.name != "nt":
            pytest.skip("仅 Windows 大小写不敏感")
        p = photo_factory("Case.jpg")
        p2 = str(tmp_path / "case.JPG")
        os.rename(p, p2)
        wnd.add_paths([p2, str(tmp_path / "CASE.jpg")])
        assert len(wnd.records) == 1
        assert len(wnd.records) == 1

    def test_out_dir_autofill(self, wnd, photo_factory):
        p = photo_factory("o.jpg")
        wnd.add_paths([p])
        assert wnd.ed_out.text().endswith(gui_mod.OUT_DIR)

    def test_clear(self, wnd, photo_factory):
        wnd.add_paths([photo_factory("c.jpg")])
        wnd.clear_all()
        assert len(wnd.records) == 0 and wnd.ed_out.text() == ""


class TestSwitchPreservesData:
    """回归：切图时 textChanged 触发回写，旧版会把 GPS/地点覆盖成空。"""

    def test_switch_keeps_gps(self, wnd, photo_factory):
        p1 = photo_factory("s1.jpg", lat=39.9042, lon=116.4074)
        p2 = photo_factory("s2.jpg", lat=31.2304, lon=121.4737)
        wnd.add_paths([p1, p2])
        assert wnd.records[p1]["gps"] == "39.904200, 116.407400"
        assert wnd.records[p2]["gps"] == "31.230400, 121.473700"

        wnd.list_widget.setCurrentRow(1)
        assert wnd.ed_gps.text() == "31.230400, 121.473700"
        wnd.list_widget.setCurrentRow(0)
        assert wnd.ed_gps.text() == "39.904200, 116.407400"

        assert all(r["gps"] for r in wnd.records.values())

    def test_edit_one_not_leak(self, wnd, photo_factory):
        p1 = photo_factory("e1.jpg")
        p2 = photo_factory("e2.jpg")
        wnd.add_paths([p1, p2])
        wnd.list_widget.setCurrentRow(0)
        wnd.ed_place.setText("北京")
        assert wnd.records[p1]["place"] == "北京"
        assert wnd.records[p2]["place"] == ""  # 未编辑的不受影响


class TestApplyAll:
    def test_apply_place_all(self, wnd, photo_factory):
        ps = [photo_factory("ap%d.jpg" % i) for i in range(3)]
        wnd.add_paths(ps)
        wnd.list_widget.setCurrentRow(0)
        wnd.ed_place.setText("北京市东城区王府井大街")
        wnd.apply_all(wnd.ed_place)
        assert all(r["place"] == "北京市东城区王府井大街" for r in wnd.records.values())


class TestThumbCache:
    def test_cache_grows_bounded(self, wnd, photo_factory):
        # 500 张小图：缓存放得下但必须有预算上限可工作
        ps = [photo_factory("t%03d.jpg" % i, size=(200, 150)) for i in range(20)]
        wnd.add_paths(ps)
        for i in range(20):
            wnd.list_widget.setCurrentRow(i)
        assert len(wnd.thumb_cache) > 0
        assert wnd.thumb_cache.total_bytes() <= wnd.thumb_cache._max_bytes


class TestRun:
    def test_run_full_flow(self, wnd, photo_factory, tmp_path):
        import hashlib

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        p1 = str(src_dir / "a.jpg")
        p2 = str(src_dir / "b.jpg")
        Image.new("RGB", (300, 200), (10, 60, 120)).save(p1, "JPEG", quality=90)
        Image.new("RGB", (300, 200), (60, 120, 10)).save(p2, "JPEG", quality=90)
        md5_1 = hashlib.md5(open(p1, "rb").read()).hexdigest()

        wnd.add_paths([p1, p2])
        out = str(tmp_path / "输出")
        wnd.ed_out.setText(out)
        wnd.run()

        assert os.path.isdir(out)
        outs = sorted(os.listdir(out))
        assert outs == ["a.jpg", "b.jpg"]
        assert hashlib.md5(open(p1, "rb").read()).hexdigest() == md5_1  # 原图不变
        assert not [n for n in outs if n.endswith(".__wm_tmp__")]       # 无残留

    def test_run_refuses_same_dir(self, wnd, photo_factory, tmp_path):
        import hashlib

        src_dir = tmp_path / "src2"
        src_dir.mkdir()
        p = str(src_dir / "x.jpg")
        Image.new("RGB", (100, 100), (5, 5, 5)).save(p, "JPEG")
        before = hashlib.md5(open(p, "rb").read()).hexdigest()

        wnd.add_paths([p])
        wnd.ed_out.setText(str(src_dir))  # 输出=源目录，必须被拒绝
        wnd.run()
        assert hashlib.md5(open(p, "rb").read()).hexdigest() == before
        assert FakeBox.called["warn"] >= 1  # 弹了拒绝提示

    def test_run_skip_broken_file(self, wnd, photo_factory, photo_broken, tmp_path):
        # 坏文件混入批次：单张失败，其余照常成功
        p_ok = str(tmp_path / "ok.jpg")
        Image.new("RGB", (100, 100), (7, 7, 7)).save(p_ok, "JPEG")
        wnd.add_paths([p_ok, photo_broken])
        out = str(tmp_path / "out3")
        wnd.ed_out.setText(out)
        wnd.run()
        assert os.path.exists(os.path.join(out, "ok.jpg"))
        assert FakeBox.called["info"] >= 1
