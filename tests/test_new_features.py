# -*- coding: utf-8 -*-
"""新增功能测试：列表右键菜单操作、常用地址库、烧录期间加锁。"""
import os

import pytest
from PIL import Image

import watermark_camera.gui as gui_mod
from watermark_camera.core import default_places_path, load_places, save_places

try:
    import PySide2  # noqa: F401
    pyside_ok = True
except ImportError:
    try:
        import PySide6  # noqa: F401
        pyside_ok = True
    except ImportError:
        pyside_ok = False

pytestmark = pytest.mark.skipif(not pyside_ok, reason="无 PySide2/PySide6，跳过 GUI 测试")

QApplication = gui_mod.QApplication


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def wnd(qapp, tmp_path, monkeypatch):
    # 常用地址库指到临时目录，不污染用户真实库
    monkeypatch.setattr(gui_mod, "load_places", lambda *a, **k: load_places(str(tmp_path / "p.json")))
    w = gui_mod.WatermarkApp()
    w.places_file = str(tmp_path / "p.json")
    yield w
    w.close()


class FakeBox(object):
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


class TestRemoveMenu:
    def test_remove_item(self, wnd, photo_factory):
        ps = [photo_factory("r%d.jpg" % i) for i in range(3)]
        wnd.add_paths(ps)
        wnd.list_widget.setCurrentRow(1)
        wnd.remove_current()
        assert len(wnd.records) == 2
        assert ps[1] not in wnd.records
        assert wnd.lbl_count.text() == "共 2 张"

    def test_remove_last_then_empty(self, wnd, photo_factory):
        p = photo_factory("only.jpg")
        wnd.add_paths([p])
        wnd.list_widget.setCurrentRow(0)
        wnd.remove_current()
        assert len(wnd.records) == 0
        assert wnd.current is None

    def test_remove_keeps_disk_file(self, wnd, photo_factory):
        p = photo_factory("keep.jpg")
        wnd.add_paths([p])
        wnd.list_widget.setCurrentRow(0)
        wnd.remove_current()
        assert os.path.exists(p)  # 只从列表移除，不动文件

    def test_remove_blocked_while_burning(self, wnd, photo_factory):
        p = photo_factory("busy.jpg")
        wnd.add_paths([p])
        wnd.list_widget.setCurrentRow(0)
        wnd._burning = True
        wnd.remove_current()
        assert len(wnd.records) == 1  # 烧录中拒绝移除
        assert FakeBox.called["info"] >= 1
        wnd._burning = False


class TestPlacesLib:
    def test_save_and_reload(self, wnd, photo_factory, tmp_path, monkeypatch):
        p = photo_factory("pl.jpg")
        wnd.add_paths([p])
        wnd.list_widget.setCurrentRow(0)
        wnd.ed_place.setText("北京市东城区")
        wnd.ed_gps.setText("39.904200, 116.407400")
        # save_current_place 内部用 load_places/save_places —— 指向临时文件
        monkeypatch.setattr(gui_mod, "save_places",
                            lambda pls, *a, **k: save_places(pls, wnd.places_file))
        monkeypatch.setattr(gui_mod, "load_places", lambda *a, **k: load_places(wnd.places_file))
        wnd.save_current_place()
        data = load_places(wnd.places_file)
        assert len(data) == 1
        assert data[0][1] == "北京市东城区"
        assert data[0][2] == "39.904200, 116.407400"

    def test_pick_fills_fields(self, wnd, photo_factory, tmp_path, monkeypatch):
        save_places([("家", "北京市朝阳区", "39.900000, 116.400000")], wnd.places_file)
        monkeypatch.setattr(gui_mod, "load_places", lambda *a, **k: load_places(wnd.places_file))
        wnd.reload_places()
        p = photo_factory("pick.jpg")
        wnd.add_paths([p])
        wnd.list_widget.setCurrentRow(0)
        wnd.on_pick_place(0)
        assert wnd.ed_place.text() == "北京市朝阳区"
        assert wnd.ed_gps.text() == "39.900000, 116.400000"

    def test_overwrite_same_name(self, tmp_path):
        f = str(tmp_path / "ov.json")
        save_places([("A", "旧地点", "1, 2")], f)
        save_places([("A", "新地点", "3, 4")], f)
        data = load_places(f)
        assert len(data) == 1 and data[0][1] == "新地点"

    def test_corrupt_file_returns_empty(self, tmp_path):
        f = tmp_path / "bad.json"
        f.write_text("{not json", encoding="utf-8")
        assert load_places(str(f)) == []

    def test_missing_file_returns_empty(self, tmp_path):
        assert load_places(str(tmp_path / "nope.json")) == []


class TestBurnLock:
    def test_add_blocked_while_burning(self, wnd, photo_factory):
        wnd._burning = True
        try:
            wnd.add_paths([photo_factory("blk.jpg")])
            assert len(wnd.records) == 0  # 被拒
        finally:
            wnd._burning = False

    def test_clear_blocked_while_burning(self, wnd, photo_factory):
        wnd.add_paths([photo_factory("keep2.jpg")])
        wnd._burning = True
        try:
            wnd.clear_all()
            assert len(wnd.records) == 1  # 被拒
        finally:
            wnd._burning = False
