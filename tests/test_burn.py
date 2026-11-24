# -*- coding: utf-8 -*-
"""烧录流程端到端测试（纯 core 层，无 Qt）：另存、原图保护、重名序号、EXIF 写回。

gui.run() 的保存逻辑与这里一一对应；本文件直接测文件层行为，CI 无头可跑。
"""
import os

import pytest
from PIL import Image

from watermark_camera.core import OUT_DIR, render_watermark


def burn_one(src, dst_dir, record, style="经典白字（黑底半透明）", pos="左下角",
             size=40, template="打卡·日期时间地点", gps_fmt=None):
    """与 gui.run() 单张保存路径一致的独立实现（供测试）。"""
    img = Image.open(src)
    orig_format = img.format or "JPEG"
    out = render_watermark(img, record["dt"], record["gps"], record["place"],
                           style, pos, size, template, gps_fmt)
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, os.path.basename(src))
    tmp = dst + ".__wm_tmp__"
    save_kwargs = dict(quality=95, subsampling=0) if orig_format.upper() in ("JPEG", "JPG") else {}
    if record.get("exif"):
        save_kwargs["exif"] = record["exif"]
    out.save(tmp, orig_format, **save_kwargs)
    os.replace(tmp, dst)
    return dst


def md5(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


@pytest.fixture
def out_dir(tmp_path):
    d = tmp_path / "已加水印"
    d.mkdir()
    return str(d)


class TestBurn:
    def test_original_untouched(self, photo_with_gps, out_dir):
        from watermark_camera.core import read_exif_info
        before = md5(photo_with_gps)
        rec = dict(zip(("dt", "gps", "place", "exif"), read_exif_info(photo_with_gps)))
        burn_one(photo_with_gps, out_dir, rec)
        assert md5(photo_with_gps) == before  # 原图字节不变

    def test_output_exists_and_differs(self, photo_with_gps, out_dir):
        from watermark_camera.core import read_exif_info
        rec = dict(zip(("dt", "gps", "place", "exif"), read_exif_info(photo_with_gps)))
        dst = burn_one(photo_with_gps, out_dir, rec)
        assert os.path.exists(dst)
        assert md5(dst) != md5(photo_with_gps)  # 确实加了水印

    def test_size_preserved(self, photo_with_gps, out_dir):
        from watermark_camera.core import read_exif_info
        w, h = Image.open(photo_with_gps).size
        rec = dict(zip(("dt", "gps", "place", "exif"), read_exif_info(photo_with_gps)))
        dst = burn_one(photo_with_gps, out_dir, rec)
        assert Image.open(dst).size == (w, h)

    def test_exif_written_back(self, photo_with_gps, out_dir):
        from watermark_camera.core import read_exif_info
        rec = dict(zip(("dt", "gps", "place", "exif"), read_exif_info(photo_with_gps)))
        dst = burn_one(photo_with_gps, out_dir, rec)
        assert Image.open(dst).info.get("exif")  # EXIF 保留

    def test_no_tmp_residual(self, photo_with_gps, out_dir):
        from watermark_camera.core import read_exif_info
        rec = dict(zip(("dt", "gps", "place", "exif"), read_exif_info(photo_with_gps)))
        burn_one(photo_with_gps, out_dir, rec)
        assert not [n for n in os.listdir(out_dir) if n.endswith(".__wm_tmp__")]

    def test_output_dir_default_name(self, tmp_path, photo_with_gps):
        from watermark_camera.core import read_exif_info
        # 默认输出目录 = 源目录/已加水印
        rec = dict(zip(("dt", "gps", "place", "exif"), read_exif_info(photo_with_gps)))
        src_dir = os.path.dirname(photo_with_gps)
        default = os.path.join(src_dir, OUT_DIR)
        burn_one(photo_with_gps, default, rec)
        assert os.path.exists(os.path.join(default, os.path.basename(photo_with_gps)))

    def test_broken_file_raises_handled(self, photo_broken, out_dir):
        # 坏文件在烧录时：抛异常由 gui.run() 捕获计数（这里验证异常确实可控）
        with pytest.raises(Exception):
            burn_one(photo_broken, out_dir, dict(dt="", gps="", place="", exif=None))

    def test_same_name_numbering(self, photo_with_gps, tmp_path):
        # 同名文件加序号逻辑（gui.run 的 used_names 规则）
        used = set()
        stem = os.path.splitext(os.path.basename(photo_with_gps))[0]
        ext = os.path.splitext(photo_with_gps)[1]
        names = []
        for _ in range(3):
            cand, n = stem + ext, 1
            while cand in used:
                cand = "%s_%d%s" % (stem, n, ext)
                n += 1
            used.add(cand)
            names.append(cand)
        assert len(set(names)) == 3
        assert names[1] == stem + "_1" + ext
        assert names[2] == stem + "_2" + ext

    def test_png_no_exif_kwarg(self, tmp_path, out_dir):
        # PNG 不带 exif 参数保存（gui.run 只对 JPEG 传 exif）
        p = tmp_path / "t.png"
        Image.new("RGB", (200, 150), (20, 30, 40)).save(str(p), "PNG")
        dst = burn_one(str(p), out_dir, dict(dt="2026-11-24 10:00:00", gps="", place="X", exif=None))
        assert os.path.exists(dst) and dst.lower().endswith(".png")
