# -*- coding: utf-8 -*-
"""核心逻辑测试：日期解析 / 经纬度格式 / 模板 / EXIF 读取。全部无头，CI 可跑。"""
import datetime

import pytest
from PIL import Image

from watermark_camera.core import (
    GPS_FORMATS, STYLES, TEMPLATES, ThumbnailCache,
    format_gps, gps_to_dms, make_lines, parse_datetime, read_exif_info,
    render_watermark,
)


# ---------- 日期时间 ----------

class TestParseDatetime:
    def test_exif_colon_date(self):
        d, t, w = parse_datetime("2026:11:24 18:30:02")
        assert (d, t, w) == ("2026-11-24", "18:30:02", "星期二")

    def test_dash_date(self):
        d, t, w = parse_datetime("2026-11-24 18:30:02")
        assert (d, t, w) == ("2026-11-24", "18:30:02", "星期二")

    def test_cn_date(self):
        d, t, w = parse_datetime("2026年11月24日 08:09")
        assert d == "2026-11-24" and t == "08:09"
        assert w == "星期二"

    def test_date_only_no_time(self):
        d, t, _ = parse_datetime("2026-11-24")
        assert d == "2026-11-24" and t == ""

    def test_empty(self):
        d, t, w = parse_datetime("")
        assert d == "" and t == "" and w == ""

    def test_none(self):
        d, t, _ = parse_datetime(None)
        assert d == "" and t == ""

    def test_garbage_falls_back_to_date(self):
        # 既无日期也无时间：原文进 date 字段（GUI 显示用）
        d, t, _ = parse_datetime("随便什么文字")
        assert d == "随便什么文字" and t == ""

    def test_invalid_time_rejected(self):
        # 非法时间（26:70）不采用，只留日期 —— 防 2026:11:24 被当 26:11:24 的回归项
        d, t, _ = parse_datetime("2026-11-24 26:70:00")
        assert d == "2026-11-24" and t == ""

    def test_invalid_calendar_date_still_formats(self):
        # 11月31日不存在：date 仍格式化输出，weekday 留空不抛异常
        d, t, w = parse_datetime("2026-11-31 10:00:00")
        assert d == "2026-11-31" and t == "10:00:00" and w == ""

    @pytest.mark.parametrize("y,m,d,weekday", [
        (2026, 11, 24, "星期二"), (2026, 1, 1, "星期四"), (2000, 2, 29, "星期二"),
    ])
    def test_weekday(self, y, m, d, weekday):
        _, _, w = parse_datetime("%04d-%02d-%02d" % (y, m, d))
        assert w == weekday


# ---------- 经纬度 ----------

G = "39.904200, 116.407400"


class TestFormatGps:
    def test_decimal_default(self):
        assert format_gps(G) == "N39.904200°, E116.407400°"

    def test_decimal_cn(self):
        assert format_gps(G, GPS_FORMATS[1]) == "北纬 39.904200° 东经 116.407400°"

    def test_dms_suffix(self):
        assert format_gps(G, GPS_FORMATS[2]) == "39°54′15″N, 116°24′27″E"

    def test_dms_prefix(self):
        assert format_gps(G, GPS_FORMATS[3]) == "N39°54′15″ E116°24′27″"

    def test_plain(self):
        assert format_gps(G, GPS_FORMATS[4]) == "39.904200, 116.407400"

    def test_south_west(self):
        assert format_gps("-33.868800, -70.669300") == "S33.868800°, W70.669300°"

    def test_invalid_passthrough(self):
        assert format_gps("不是经纬度") == "不是经纬度"
        assert format_gps("") == ""

    def test_chinese_comma(self):
        assert format_gps("39.904200，116.407400") == "N39.904200°, E116.407400°"

    def test_no_space(self):
        # 固定 6 位小数输出（与水印相机 App 一致）
        assert format_gps("39.9042,116.4074") == "N39.904200°, E116.407400°"

    def test_dms_carry(self):
        # 秒进位：0.9999999 度 → 0°59′60″ 应进位成 1°00′00″
        v = format_gps("0.9999999, 116.407400", GPS_FORMATS[3])
        assert v.startswith("N1°00′")

    def test_legacy_api(self):
        assert "N39°" in gps_to_dms(G)

    def test_format_count(self):
        assert len(GPS_FORMATS) == 5

    def test_template_count(self):
        assert len(TEMPLATES) == 5

    def test_style_count(self):
        assert len(STYLES) == 4


# ---------- 模板 ----------

class TestMakeLines:
    def test_punch_template(self):
        lines = make_lines("2026-11-24 10:15:30", G, "北京", "打卡·日期时间地点")
        texts = [t for t, _ in lines]
        assert texts == ["2026-11-24", "10:15:30", "北京", "N39.904200°, E116.407400°"]
        assert lines[1][1] is True  # time 是主字号

    def test_unknown_template_fallback(self):
        lines = make_lines("2026-11-24 10:15:30", G, "", "不存在的模板")
        assert lines  # 回退到默认模板，不抛异常

    def test_empty_everything_placeholder(self):
        lines = make_lines("", "", "", "打卡·日期时间地点")
        assert lines == [("未读取到 EXIF（请手动填写）", False)]

    def test_weekday_line(self):
        lines = make_lines("2026-11-24 10:15:30", G, "", "年份在上·大字时间")
        texts = [t for t, _ in lines]
        assert "星期二" in texts


# ---------- EXIF 读取 ----------

class TestReadExif:
    def test_full(self, photo_with_gps, verify_exif):
        verify_exif(photo_with_gps, dt="2026-11-24 10:15:30", lat=39.9042, lon=116.4074)

    def test_broken_file_never_raises(self, photo_broken):
        # 坏文件：返回全空，不抛异常（导入大文件夹时一张坏图不能中断流程）
        assert read_exif_info(photo_broken) == ("", "", "", None)

    def test_not_exist(self):
        assert read_exif_info("Z:/不存在/xx.jpg") == ("", "", "", None)

    def test_plain_no_exif(self, photo_plain):
        dt, gps, place, exif = read_exif_info(photo_plain)
        assert dt == "" and gps == "" and place == ""

    def test_exif_bytes_kept(self, photo_with_gps):
        _, _, _, exif = read_exif_info(photo_with_gps)
        assert exif  # 原始 EXIF 字节被保留（烧录时写回）


# ---------- 渲染 ----------

class TestRender:
    BASE = ("2026-11-24 10:15:30", G, "北京市东城区")

    def _img(self, size=(800, 600)):
        return Image.new("RGB", size, (70, 110, 160))

    def test_render_returns_image(self):
        out = render_watermark(self._img(), *self.BASE,
                               "经典白字（黑底半透明）", "左下角", 40)
        assert isinstance(out, Image.Image)
        assert out.size == (800, 600)

    def test_original_not_mutated(self):
        img = self._img()
        before = list(img.getdata())[:50]
        render_watermark(img, *self.BASE, "经典白字（黑底半透明）", "左下角", 40)
        assert list(img.getdata())[:50] == before  # 不改传入对象

    @pytest.mark.parametrize("tpl", list(TEMPLATES))
    def test_all_templates(self, tpl):
        out = render_watermark(self._img(), *self.BASE, tpl_name(tpl), "左下角", 40, template=tpl)
        assert isinstance(out, Image.Image)

    @pytest.mark.parametrize("style", list(STYLES))
    def test_all_styles(self, style):
        out = render_watermark(self._img(), *self.BASE, style, "左下角", 40)
        assert isinstance(out, Image.Image)

    @pytest.mark.parametrize("pos", ["左下角", "右下角", "左上角", "右上角"])
    def test_all_positions(self, pos):
        out = render_watermark(self._img(), *self.BASE, "经典白字（黑底半透明）", pos, 40)
        assert isinstance(out, Image.Image)

    def test_tiny_image_not_crash(self):
        # 极小图（字号缩放下限）：不崩溃
        out = render_watermark(self._img((16, 16)), *self.BASE,
                               "经典白字（黑底半透明）", "左下角", 40)
        assert isinstance(out, Image.Image)

    def test_zero_size_guard(self):
        img = Image.new("RGB", (0, 0))
        out = render_watermark(img, *self.BASE, "经典白字（黑底半透明）", "左下角", 40)
        assert isinstance(out, Image.Image)

    def test_watermark_actually_drawn(self):
        # 左下角水印：左下角区域应有像素变化
        img = self._img()
        out = render_watermark(img, *self.BASE, "经典白字（黑底半透明）", "左下角", 40)
        box_before = img.crop((0, 500, 400, 600)).getdata()
        box_after = out.crop((0, 500, 400, 600)).getdata()
        assert box_before != box_after

    def test_unknown_style_fallback(self):
        out = render_watermark(self._img(), *self.BASE, "不存在的配色", "左下角", 40)
        assert isinstance(out, Image.Image)


def tpl_name(t):
    return "经典白字（黑底半透明）"


# ---------- 缩略图缓存（鲁棒性新项） ----------

class TestThumbnailCache:
    def test_put_get(self):
        c = ThumbnailCache(max_bytes=10 * 1024 * 1024)
        img = Image.new("RGB", (100, 100), (1, 2, 3))
        c.put("a", img)
        got = c.get("a")
        assert got is not None and got.size == (100, 100)

    def test_lru_evict(self):
        # 预算只够放 2 张：放第 3 张时最旧的被淘汰
        c = ThumbnailCache(max_bytes=100 * 100 * 3 * 2)
        for name in "abc":
            c.put(name, Image.new("RGB", (100, 100), (9, 9, 9)))
        assert c.get("a") is None
        assert c.get("b") is not None
        assert c.get("c") is not None

    def test_get_touches_lru(self):
        c = ThumbnailCache(max_bytes=100 * 100 * 3 * 2)
        c.put("a", Image.new("RGB", (100, 100)))
        c.put("b", Image.new("RGB", (100, 100)))
        c.get("a")  # a 变最新
        c.put("c", Image.new("RGB", (100, 100)))  # 淘汰的应是 b
        assert c.get("a") is not None
        assert c.get("b") is None

    def test_clear(self):
        c = ThumbnailCache()
        c.put("a", Image.new("RGB", (100, 100)))
        c.clear()
        assert len(c) == 0 and c.get("a") is None
        assert c.total_bytes() == 0

    def test_copy_isolation(self):
        # 返回副本：调用方改图不影响缓存内容
        c = ThumbnailCache()
        c.put("a", Image.new("RGB", (50, 50), (0, 0, 0)))
        got = c.get("a")
        got.paste((255, 255, 255), (0, 0, 50, 50))
        again = c.get("a")
        assert again.getpixel((0, 0)) == (0, 0, 0)

    def test_budget_respected(self):
        c = ThumbnailCache(max_bytes=100 * 100 * 3)  # 只够 1 张
        for i in range(20):
            c.put(str(i), Image.new("RGB", (100, 100)))
        assert c.total_bytes() <= 100 * 100 * 3
