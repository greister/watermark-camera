# -*- coding: utf-8 -*-
"""pytest 共享夹具：自动生成带 EXIF/GPS 的测试照片，不依赖手工素材。"""
import os

import pytest
from PIL import Image

from watermark_camera.core import read_exif_info

try:
    import piexif
except ImportError:
    piexif = None


def _gps_exif(lat, lon):
    """生成 GPS IFD 的 piexif 字典（度分秒 + 方向参考）。"""
    def to_dms(v):
        v = abs(v)
        d = int(v)
        m = int((v - d) * 60)
        s = round((v - d - m / 60.0) * 3600.0 * 10000)
        return ((d, 1), (m, 1), (s, 10000))

    lat_ref = b"N" if lat >= 0 else b"S"
    lon_ref = b"E" if lon >= 0 else b"W"
    return {
        piexif.GPSIFD.GPSLatitudeRef: lat_ref,
        piexif.GPSIFD.GPSLatitude: to_dms(lat),
        piexif.GPSIFD.GPSLongitudeRef: lon_ref,
        piexif.GPSIFD.GPSLongitude: to_dms(lon),
    }


def make_photo(path, dt="2026:11:24 10:15:30", lat=None, lon=None, size=(800, 600),
               color=(70, 110, 160)):
    """生成一张测试 JPEG：可带拍摄时间与 GPS。"""
    img = Image.new("RGB", size, color)
    save_kwargs = {}
    if piexif is not None:
        exif = {}
        if dt:
            exif.setdefault("Exif", {})[piexif.ExifIFD.DateTimeOriginal] = dt.encode("ascii")
        if lat is not None and lon is not None:
            exif.setdefault("GPS", {}).update(_gps_exif(lat, lon))
        if exif:
            save_kwargs["exif"] = piexif.dump(exif)
    img.save(path, "JPEG", quality=90, **save_kwargs)
    return path


@pytest.fixture
def photo_factory(tmp_path):
    def _factory(name, **kwargs):
        return make_photo(str(tmp_path / name), **kwargs)
    return _factory


@pytest.fixture
def photo_with_gps(photo_factory):
    return photo_factory("gps.jpg", lat=39.9042, lon=116.4074)


@pytest.fixture
def photo_plain(photo_factory):
    return photo_factory("plain.jpg", dt=None)


@pytest.fixture
def photo_broken(tmp_path):
    """内容损坏的假 JPEG：文件存在但不是图片。"""
    p = tmp_path / "broken.jpg"
    p.write_bytes(b"\xff\xd8\xff\xe0 this is not a real jpeg at all")
    return str(p)


@pytest.fixture
def verify_exif():
    """读回 EXIF 并断言核心字段。"""
    def _verify(path, dt=None, lat=None, lon=None):
        r_dt, r_gps, _, _ = read_exif_info(path)
        if dt is not None:
            assert r_dt == dt, "EXIF 时间不符：%r != %r" % (r_dt, dt)
        if lat is not None:
            expect = "%.6f, %.6f" % (lat, lon)
            assert r_gps == expect, "EXIF 经纬度不符：%r != %r" % (r_gps, expect)
        return r_dt, r_gps
    return _verify
