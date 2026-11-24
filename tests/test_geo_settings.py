# -*- coding: utf-8 -*-
"""功能1（离线坐标→地名）与功能5（记住设置）测试。"""
import os
import json

import pytest

from watermark_camera.geo import coord_to_place, is_available
from watermark_camera.core import parse_datetime


class TestGeo:
    def test_available(self):
        assert is_available() is True

    def test_beijing(self):
        assert "北京市" in coord_to_place("39.904200, 116.407400")
        assert "东城区" in coord_to_place("39.904200, 116.407400")

    def test_shanghai(self):
        r = coord_to_place("31.230400, 121.473700")
        assert "上海市" in r and "黄浦区" in r

    def test_guangzhou(self):
        r = coord_to_place("23.106600, 113.324500")
        assert "广东省" in r and "广州市" in r

    def test_chengdu(self):
        r = coord_to_place("30.572800, 104.066800")
        assert "四川省" in r and "成都市" in r

    def test_chinese_comma(self):
        assert coord_to_place("39.904200，116.407400") is not None

    def test_foreign_none(self):
        assert coord_to_place("40.712800, -74.006000") is None  # 纽约
        assert coord_to_place("35.689500, 139.691700") is None  # 东京

    def test_invalid_none(self):
        assert coord_to_place("abc") is None
        assert coord_to_place("") is None
        assert coord_to_place(None) is None

    def test_performance(self):
        import time
        t0 = time.perf_counter()
        for _ in range(50):
            coord_to_place("31.230400, 121.473700")
        avg = (time.perf_counter() - t0) / 50
        assert avg < 0.05, "单次反查 %.3fs 过慢" % avg


class TestSettings:
    def test_save_load_roundtrip(self, tmp_path, monkeypatch):
        import watermark_camera.gui as gui_mod
        monkeypatch.setattr(gui_mod, "_settings_path", lambda: str(tmp_path / "s.json"))
        gui_mod.save_settings({"tpl": "打卡·日期时间地点", "size": 52})
        loaded = gui_mod.load_settings()
        assert loaded["tpl"] == "打卡·日期时间地点"
        assert loaded["size"] == 52

    def test_missing_file_empty(self, tmp_path, monkeypatch):
        import watermark_camera.gui as gui_mod
        monkeypatch.setattr(gui_mod, "_settings_path", lambda: str(tmp_path / "none.json"))
        assert gui_mod.load_settings() == {}

    def test_restore_on_window(self, tmp_path, monkeypatch):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import PySide2  # noqa
        except ImportError:
            import PySide6  # noqa
        import watermark_camera.gui as gui_mod
        f = tmp_path / "s.json"
        f.write_text(json.dumps({"size": 66, "pos": "右上角"}), encoding="utf-8")
        monkeypatch.setattr(gui_mod, "_settings_path", lambda: str(f))
        app = gui_mod.QApplication.instance() or gui_mod.QApplication([])
        w = gui_mod.WatermarkApp()
        try:
            assert w.sp_size.value() == 66
            assert w.cb_pos.currentText() == "右上角"
        finally:
            w.close()

    def test_geo_button_wiring(self, tmp_path, monkeypatch):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import PySide2  # noqa
        except ImportError:
            import PySide6  # noqa
        import watermark_camera.gui as gui_mod
        monkeypatch.setattr(gui_mod, "_settings_path", lambda: str(tmp_path / "s.json"))
        app = gui_mod.QApplication.instance() or gui_mod.QApplication([])
        w = gui_mod.WatermarkApp()
        try:
            assert hasattr(w, "btn_geo") and hasattr(w, "chk_auto_geo")
            # 勾自动 + 有坐标 → add_paths 反查填地点
            w.chk_auto_geo.setChecked(True)
            import importlib
            from PIL import Image
            p = str(tmp_path / "g.jpg")
            Image.new("RGB", (100, 100), (9, 9, 9)).save(p, "JPEG")
            w.add_paths([p])
            rec = w.records[p]
            if rec["gps"]:
                assert "市" in rec["place"] or rec["place"] == ""  # 反查出市级地名
            # 手动按钮路径
            w.list_widget.setCurrentRow(0)
            w.ed_gps.setText("39.904200, 116.407400")
            w.fill_place_from_gps()
            assert "东城区" in w.ed_place.text()
        finally:
            w.close()
