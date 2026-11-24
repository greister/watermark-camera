# -*- coding: utf-8 -*-
"""水印相机（桌面版）— 核心逻辑层：EXIF 读取、水印文本、水印渲染。

纯 PIL，不依赖 Qt —— 可在无显示器的 CI 环境中完整测试。
GUI 层（gui.py）负责窗口与交互，本模块不 import 任何 Qt 组件。
"""
import os
import re
import sys
import json
import datetime
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

try:
    import piexif
except ImportError:  # 没装 piexif 时仍可运行，只是写回 EXIF 时跳过
    piexif = None

__all__ = [
    "EXTS", "OUT_DIR", "STYLES", "POSITIONS", "TEMPLATES", "GPS_FORMATS",
    "parse_datetime", "format_gps", "gps_to_dms", "make_lines",
    "read_exif_info", "render_watermark", "load_font", "ThumbnailCache",
    "default_places_path", "load_places", "save_places",
]

EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp")
OUT_DIR = "已加水印"


# ---------- 常用地址库（可引用的地点 + 坐标） ----------

def default_places_path():
    """常用地址库的存放位置：用户目录下固定文件，跨会话保留。"""
    if hasattr(sys, "frozen"):  # PyInstaller 打包后放 exe 同目录，绿色便携
        return os.path.join(os.path.dirname(sys.executable), "常用地址.json")
    home = os.path.expanduser("~")
    return os.path.join(home, ".watermark_camera_places.json")


def load_places(path=None):
    """读取常用地址库。返回 [(名称, 地点, 经纬度), ...]；文件不存在/损坏返回 []。"""
    p = path or default_places_path()
    if not os.path.exists(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            out = []
            for item in data:
                if isinstance(item, (list, tuple)) and len(item) == 3:
                    out.append((str(item[0]), str(item[1]), str(item[2])))
            return out
    except Exception:
        pass  # 损坏时不抛异常，当作空库
    return []


def save_places(places, path=None):
    """保存常用地址库。places 为 [(名称, 地点, 经纬度), ...]。"""
    p = path or default_places_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([list(x) for x in places], f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)  # 原子替换，不会写坏已有库

# 水印配色：名称 -> (文字RGB, 底条RGBA, 描边RGB 或 None)
STYLES = {
    "经典白字（黑底半透明）": ((255, 255, 255), (0, 0, 0, 165), (0, 0, 0)),
    "水印相机黄字（黑底）": ((255, 214, 51), (0, 0, 0, 170), (0, 0, 0)),
    "黑字（白底半透明）": ((20, 20, 20), (255, 255, 255, 200), (255, 255, 255)),
    "纯白字（描边无底）": ((255, 255, 255), (0, 0, 0, 0), (0, 0, 0)),
}
POSITIONS = ["左下角", "右下角", "左上角", "右上角"]

# 水印相机 App 风格模板：决定显示哪些行、顺序、格式
TEMPLATES = {
    "打卡·日期时间地点": ["date", "time", "place", "gps"],
    "年份在上·大字时间": ["date", "weekday", "time", "place", "gps"],
    "经纬度在上＋地点": ["gps", "place", "date", "time"],
    "简洁两行·时间地点": ["datetime", "place"],
    "纯时间地点（无经纬度）": ["date", "time", "place"],
}

WEEKDAY_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]

# 经纬度格式（水印相机 App 默认是十进制度：N39.904212°, E116.407428°）
GPS_FORMATS = [
    "十进制度 N/E（水印相机默认）",   # N39.904200°, E116.407400°
    "十进制度·北纬东经",              # 北纬 39.904200° 东经 116.407400°
    "度分秒 N/E 在后",                # 39°54′15″N, 116°24′27″E
    "度分秒 N/E 在前",                # N39°54′15″ E116°24′27″
    "纯数字（无方向无度号）",          # 39.904200, 116.407400
]


# ---------- 日期时间 ----------

def parse_datetime(s):
    """从时间字符串解析出 (date, time, weekday)。

    支持 2026-11-24 / 2026:11:24 / 2026年11月24日；
    先挖掉日期段再找时间，避免 "2026:11" 被误当成时间（历史 bug 回归项）。
    非法时间（如 26:70:00）不采用，只保留日期。
    """
    date_s = time_s = weekday_s = ""
    s = s or ""
    rest = s
    m = re.search(r"(\d{4})[-/:年](\d{1,2})[-/:月](\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        date_s = "%04d-%02d-%02d" % (y, mo, d)
        try:
            weekday_s = WEEKDAY_CN[datetime.date(y, mo, d).weekday()]
        except Exception:
            pass
        rest = s[:m.start()] + " " + s[m.end():]
    tm = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", rest)
    if tm:
        hh, mm = int(tm.group(1)), int(tm.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            time_s = "%02d:%02d" % (hh, mm)
            if tm.group(3):
                time_s += ":" + tm.group(3)
    if not date_s and not time_s:
        date_s = s
    return date_s, time_s, weekday_s


# ---------- 经纬度 ----------

def _split_gps(gps_str):
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*[,，\s]\s*(-?\d+(?:\.\d+)?)", gps_str or "")
    if not m:
        return None
    return float(m.group(1)), float(m.group(2))


def gps_to_dms(gps_str):
    """旧接口，保留兼容：'39.904200, 116.407400' -> 'N39°54′15″ E116°24′26″'。"""
    return format_gps(gps_str, GPS_FORMATS[3])


def format_gps(gps_str, fmt=None):
    """按指定格式输出经纬度，默认十进制度（与手机水印相机一致）。"""
    v = _split_gps(gps_str)
    if v is None:
        return gps_str or ""
    lat, lon = v
    fmt = fmt or GPS_FORMATS[0]
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"

    if fmt == GPS_FORMATS[0]:
        return "%s%.6f°, %s%.6f°" % (ns, abs(lat), ew, abs(lon))
    if fmt == GPS_FORMATS[1]:
        return "北纬 %.6f° 东经 %.6f°" % (lat, lon)
    if fmt == GPS_FORMATS[4]:
        return "%.6f, %.6f" % (lat, lon)

    def dms(val):
        a = abs(val)
        d = int(a)
        mm = (a - d) * 60
        mi = int(mm)
        sec = int(round((mm - mi) * 60))
        if sec == 60:
            sec = 0
            mi += 1
        if mi == 60:
            mi = 0
            d += 1
        return "%d°%02d′%02d″" % (d, mi, sec)

    if fmt == GPS_FORMATS[2]:
        return "%s%s, %s%s" % (dms(lat), ns, dms(lon), ew)
    return "%s%s %s%s" % (ns, dms(lat), ew, dms(lon))


def make_lines(dt, gps, place, template, gps_fmt=None):
    """根据模板生成 [(文字, 是否主字号), ...]。"""
    date_s, time_s, weekday_s = parse_datetime(dt)
    gps_text = format_gps(gps, gps_fmt)
    parts = {
        "date": (date_s, False),
        "time": (time_s, True),
        "datetime": (" ".join(x for x in (date_s, time_s) if x), True),
        "weekday": (weekday_s, False),
        "place": (place, False),
        "gps": (gps_text, False),
    }
    keys = TEMPLATES.get(template, TEMPLATES["打卡·日期时间地点"])
    lines = []
    for k in keys:
        text, is_main = parts.get(k, ("", False))
        if text:
            lines.append((text, is_main))
    if not lines:
        lines = [("未读取到 EXIF（请手动填写）", False)]
    return lines


# ---------- EXIF ----------

def dms_to_decimal(dms, ref):
    try:
        deg = float(dms[0])
        minutes = float(dms[1])
        sec = float(dms[2])
    except Exception:
        return None
    val = deg + minutes / 60.0 + sec / 3600.0
    if ref in (b"S", b"W", "S", "W"):
        val = -val
    return val


def normalize_dt(s):
    """把 2026:11:24 10:15:30 整理成 2026-11-24 10:15:30。"""
    if not s:
        return ""
    s = str(s).strip()
    parts = s.split(" ")
    if len(parts) >= 2 and ":" in parts[0] and parts[0].count(":") == 2:
        parts[0] = parts[0].replace(":", "-", 2)
    return " ".join(parts)


def read_exif_info(path):
    """读取照片 EXIF。返回 (时间, 经纬度, 地点, exif_bytes)。

    任何一步失败都只影响对应字段，函数永不抛异常（导入大文件夹时
    一张坏图不应导致整个流程中断）。
    """
    dt_str = gps_str = place_str = ""
    exif_bytes = None
    try:
        img = Image.open(path)
        exif = img.getexif()
        try:
            exif_bytes = img.info.get("exif")
        except Exception:
            pass
    except Exception:
        return "", "", "", None

    # 拍摄时间
    try:
        exif_ifd = exif.get_ifd(0x8769)
        raw = exif_ifd.get(0x9003) or exif_ifd.get(0x9004)
        if raw:
            dt_str = str(raw).strip()
    except Exception:
        pass
    if not dt_str:
        try:
            raw = exif.get(0x0132)
            if raw:
                dt_str = str(raw).strip()
        except Exception:
            pass

    # GPS 经纬度
    try:
        gps_ifd = exif.get_ifd(0x8825)
        if gps_ifd:
            lat = dms_to_decimal(gps_ifd.get(2), gps_ifd.get(1))
            lon = dms_to_decimal(gps_ifd.get(4), gps_ifd.get(3))
            if lat is not None and lon is not None:
                gps_str = "%.6f, %.6f" % (lat, lon)
    except Exception:
        pass

    # 地点：尝试 EXIF ImageDescription / XPTitle / XPComment，通常没有
    for key in (0x010E, 0x9C9B, 0x9C9C):
        try:
            v = exif.get(key)
            if isinstance(v, bytes):
                v = v.decode("utf-16-le", "ignore").strip("\x00 ").strip()
            elif isinstance(v, str):
                v = v.strip("\x00 ").strip()
            else:
                v = ""
            if v and len(v) < 120 and not v.lower().startswith(("http", "jpeg", "exif")):
                place_str = v
                break
        except Exception:
            pass

    return normalize_dt(dt_str), gps_str, place_str, exif_bytes


# ---------- 字体 ----------

# Windows / Win7：微软雅黑等；Linux CI：Noto/文泉驿等
_FONT_CANDIDATES = None


def _font_candidates():
    global _FONT_CANDIDATES
    if _FONT_CANDIDATES is None:
        win = [
            "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/arial.ttf",
        ]
        linux = [
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/wqy/wqy-microhei.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
        extra = []
        if os.environ.get("WM_FONT_PATH"):
            extra = [os.environ["WM_FONT_PATH"]]
        _FONT_CANDIDATES = (extra + win + linux) if os.name == "nt" else (extra + linux + win)
    return _FONT_CANDIDATES


@lru_cache(maxsize=64)
def _load_font_cached(size, bold):
    if bold:
        # 粗体候选放在最前（同族优先粗体，找不到再退常规体）
        bd = [p for p in _font_candidates() if "bd" in os.path.basename(p).lower()
              or "bold" in os.path.basename(p).lower()]
        rest = [p for p in _font_candidates() if p not in bd]
        cands = bd + rest
    else:
        cands = _font_candidates()
    for p in cands:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def load_font(size, bold=True):
    return _load_font_cached(int(size), bool(bold))


# ---------- 水印渲染 ----------

def render_watermark(img, dt, gps, place, style_name, position, base_size,
                     template=None, gps_fmt=None):
    """在 PIL Image 上绘制水印并返回新图（不改原对象）。"""
    img = img.convert("RGB")
    w, h = img.size
    if w <= 0 or h <= 0:
        return img
    # 字号按图宽等比缩放（基准 1120px），保证预览与成品的水印占比一致（所见即所得）
    fs = max(14, int(base_size * w / 1120.0))
    font_main = load_font(fs, True)
    font_sub = load_font(max(12, int(fs * 0.78)), False)
    tpl = template or ("打卡·日期时间地点" if "打卡" in TEMPLATES else list(TEMPLATES)[0])
    lines = [(text, font_main if is_main else font_sub, 1.0 if is_main else 0.94)
             for text, is_main in make_lines(dt, gps, place, tpl, gps_fmt)]

    style = STYLES.get(style_name) or STYLES["经典白字（黑底半透明）"]
    text_color, bar_rgba, stroke = style
    draw = ImageDraw.Draw(img)
    line_heights = []
    widths = []
    for text, font, _ in lines:
        bb = draw.textbbox((0, 0), text, font=font)
        widths.append(bb[2] - bb[0])
        line_heights.append(bb[3] - bb[1] + int(fs * 0.30))
    pad_x = int(fs * 0.75)
    pad_y = int(fs * 0.55)
    gap = int(fs * 0.18)
    block_w = max(widths) + pad_x * 2
    block_h = sum(line_heights) + gap * (len(lines) - 1) + pad_y * 2

    margin = int(fs * 0.9)
    if "左" in position:
        x0 = margin
    else:
        x0 = w - block_w - margin
    if "上" in position:
        y0 = margin
    else:
        y0 = h - block_h - margin
    x0 = max(0, x0)
    y0 = max(0, y0)

    # 半透明底条（圆角）
    if bar_rgba[3] > 0:
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        r = int(fs * 0.35)
        od.rounded_rectangle([x0, y0, x0 + block_w, y0 + block_h], radius=r, fill=bar_rgba)
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(img)

    # 文字（Pillow 内置描边，一次绘制，避免逐像素 Python 循环）
    y = y0 + pad_y
    sw = max(1, int(fs * 0.055)) if stroke is not None else 0
    for (text, font, alpha), lh in zip(lines, line_heights):
        col = tuple(int(c * alpha) for c in text_color)
        x = x0 + pad_x
        if sw:
            draw.text((x, y), text, font=font, fill=col,
                      stroke_width=sw, stroke_fill=stroke)
        else:
            draw.text((x, y), text, font=font, fill=col)
        y += lh + gap
    return img


# ---------- 缩略图缓存（鲁棒性：内存上限） ----------

class ThumbnailCache(object):
    """带内存上限的缩略图缓存。

    旧实现用 dict 无限增长：导入 2000 张照片会缓存 2000 张 1120px
    RGB 图（约 3.7MB/张 → 7GB+），老机器直接内存耗尽。
    本实现：总像素数超限时按 LRU 淘汰；bytes 预算约 256MB。
    返回副本，调用方改图不影响缓存（与旧行为一致）。
    """

    def __init__(self, max_bytes=256 * 1024 * 1024):
        self._max_bytes = max_bytes
        self._store = {}     # path -> PIL.Image
        self._order = []     # 访问顺序，尾部最新
        self._bytes = 0

    def __len__(self):
        return len(self._store)

    def __contains__(self, path):
        return path in self._store

    def _size_of(self, img):
        return img.size[0] * img.size[1] * 3  # RGB 估算

    def _touch(self, path):
        if path in self._order:
            self._order.remove(path)
        self._order.append(path)

    def _evict(self):
        while self._bytes > self._max_bytes and self._order:
            victim = self._order.pop(0)
            img = self._store.pop(victim, None)
            if img is not None:
                self._bytes -= self._size_of(img)

    def get(self, path):
        img = self._store.get(path)
        if img is None:
            return None
        self._touch(path)
        return img.copy()  # 返回副本：调用方改图不会污染缓存内容

    def put(self, path, img):
        if img is None:
            return
        if path in self._store:
            self._bytes -= self._size_of(self._store[path])
            del self._store[path]
        self._store[path] = img
        self._bytes += self._size_of(img)
        self._touch(path)
        self._evict()

    def clear(self):
        self._store.clear()
        del self._order[:]
        self._bytes = 0

    def total_bytes(self):
        return self._bytes
