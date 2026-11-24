# -*- coding: utf-8 -*-
"""功能1（离线坐标→地名）与功能5（记住设置）测试。"""
import os
import json

import pytest

class TestSearchDeep:
    def test_district_level(self):
        r = search_deep("武侯", 10)
        assert any(x[0] == "四川省 成都市 武侯区" and x[3] == "district" for x in r)

    def test_street_level(self):
        r = search_deep("簇桥", 10)
        assert r and r[0][0] == "四川省 成都市 武侯区 簇桥街道" and r[0][3] == "street"

    def test_village_level(self):
        r = search_deep("多福巷", 10)
        assert r and r[0][3] == "village"
        assert "东华门街道" in r[0][0] and "多福巷" in r[0][0]

    def test_village_shanghai(self):
        r = search_deep("月浦十村", 10)
        assert r and "宝山区" in r[0][0] and "月浦镇" in r[0][0]

    def test_level_filter(self):
        assert all(x[3] == "street" for x in search_deep("武侯", 10, level="street"))
        assert all(x[3] == "village" for x in search_deep("多福巷", 10, level="village"))

    def test_fuzzy_prefix(self):
        # 模糊：前缀匹配
        r = search_deep("簇桥街道", 10)
        assert any("簇桥街道" in x[0] for x in r)

    def test_empty(self):
        assert search_deep("") == []
        assert search_deep(None) == []

    def test_result_coords_usable(self):
        # 坐标闭环：填入后能被 coord_to_place 解析
        r = search_deep("簇桥", 5)
        gps = "%.6f, %.6f" % (r[0][1], r[0][2])
        back = coord_to_place(gps)
        assert back and "武侯区" in back

    def test_garbage(self):
        assert search_deep("zzzzz999") == []


from watermark_camera.geo import coord_to_place, search_places, search_deep, is_available
from watermark_camera.core import parse_datetime


class TestSearchPlaces:
    def test_exact_district(self):
        r = search_places("东城区", 5)
        assert r and r[0][0] == "北京市 东城区"
        assert abs(r[0][1] - 39.90) < 0.1 and abs(r[0][2] - 116.41) < 0.1

    def test_bare_name(self):
        r = search_places("东城", 5)
        assert r and r[0][0] == "北京市 东城区"

    def test_city_returns_regions(self):
        r = search_places("成都", 10)
        assert len(r) >= 5
        assert all("成都市" in x[0] for x in r)

    def test_city_core_first(self):
        # 搜市名时核心区应排前（锦江/青羊/金牛/武侯 任一进前 3）
        r = search_places("成都", 10)
        top3 = "".join(x[0] for x in r[:3])
        assert any(k in top3 for k in ("锦江", "青羊", "金牛", "武侯"))

    def test_province(self):
        r = search_places("广东", 10)
        assert r and all("广东省" in x[0] for x in r)

    def test_no_result_garbage(self):
        assert search_places("zzzzzz") == []

    def test_empty_query(self):
        assert search_places("") == []
        assert search_places(None) == []

    def test_limit(self):
        assert len(search_places("广东", 5)) <= 5

    def test_coord_format(self):
        # 结果坐标应能被 coord_to_place 的解析接受（闭环）
        r = search_places("武侯", 3)
        gps = "%.6f, %.6f" % (r[0][1], r[0][2])
        back = coord_to_place(gps)
        assert back and "武侯区" in back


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
