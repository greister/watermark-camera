# -*- coding: utf-8 -*-
"""水印相机（桌面版）：模仿手机水印相机，把 时间 / 经纬度 / 地点 烧录到照片。

- 图形界面：python -m watermark_camera
- 核心逻辑：watermark_camera.core（纯 PIL，可无头测试）
"""
__version__ = "1.0.0"

from .core import (  # noqa: F401
    EXTS, OUT_DIR, STYLES, POSITIONS, TEMPLATES, GPS_FORMATS,
    parse_datetime, format_gps, gps_to_dms, make_lines,
    read_exif_info, render_watermark, load_font, ThumbnailCache,
)
