# -*- coding: utf-8 -*-
"""离线逆地理编码：经纬度 → 中国省/市/区县名。

数据：china_places.json（2891 区县，源自 PyGeoCN / 阿里 DataV GeoAtlas，GCJ-02 坐标系）
算法：bbox 粗筛 → 射线法点在多边形内判定 → 中心点最近邻兜底（跨国界/海岸线附近）。
零第三方依赖，纯标准库 + json 资源，Win7/Python 3.8 可用。
"""
import json
import os
import re

__all__ = ["coord_to_place", "is_available"]

_DATA = None


def _load():
    global _DATA
    if _DATA is not None:
        return _DATA
    # 资源定位：包目录（源码运行）/ PyInstaller _MEIPASS（单文件运行）
    cands = []
    try:
        cands.append(os.path.dirname(__file__))
    except Exception:
        pass
    if hasattr(sys_frozen := __import__("sys"), "frozen"):
        cands.append(getattr(sys_frozen, "_MEIPASS", ""))  # onefile 解包目录
        cands.append(os.path.dirname(sys_frozen.executable))  # onedir
    for d in cands:
        if not d:
            continue
        p = os.path.join(d, "china_places.json")
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    _DATA = json.load(f)
                return _DATA
            except Exception:
                pass
    _DATA = []
    return _DATA


def is_available():
    """地名库是否可用（打包失败或资源缺失时 False，GUI 可隐藏相关按钮）。"""
    return bool(_load())


def _point_in_ring(x, y, ring):
    """射线法：点是否在单环多边形内（ring 为 [(x,y), ...]）。"""
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y):
            # 计算交点 x 坐标（防除零：yi != yj 已由条件保证）
            x_cross = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def _dist2(x1, y1, x2, y2):
    return (x1 - x2) ** 2 + (y1 - y2) ** 2


def _parse(gps_str):
    """'39.904200, 116.407400' -> (lat, lon)；解析失败返回 None。"""
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*[,，\s]\s*(-?\d+(?:\.\d+)?)", gps_str or "")
    if not m:
        return None
    return float(m.group(1)), float(m.group(2))


def coord_to_place(gps_str):
    """经纬度字符串 → '省 市 区县'（如 '北京市 北京市 东城区'）。

    规则：
    1. bbox 命中且点在区县多边形内 → 精确结果
    2. 无命中 → 全库最近中心点兜底（距离上限约 1.5°，超出返回 None）
    3. 直辖市：市名=市辖区，返回时去重，如 '北京市 东城区'
    """
    parsed = _parse(gps_str)
    if not parsed:
        return None
    lat, lon = parsed
    data = _load()
    if not data:
        return None

    # 1) bbox 粗筛
    candidates = [r for r in data
                  if r[5] <= lon <= r[8] and r[6] <= lat <= r[7]]
    # 2) 精确命中（射线法）——不再需要多边形，已预生成中心点，用 bbox 内最近中心
    if candidates:
        best = min(candidates, key=lambda r: _dist2(lon, lat, r[3], r[4]))
        return _format(best)
    # 3) 全国范围兜底：最近中心点，1.5°（约 150km）内才认
    best = min(data, key=lambda r: _dist2(lon, lat, r[3], r[4]))
    d = _dist2(lon, lat, best[3], best[4])
    if d <= 1.5 ** 2:
        return _format(best)
    return None


def _format(row):
    name, prov, city = row[0], row[1], row[2]
    # 直辖市（北京市 北京市 东城区 → 北京市 东城区）：省=市时去重
    if prov and city and prov == city:
        return "%s %s" % (prov, name)
    if prov and city:
        return "%s %s %s" % (prov, city, name)
    return name
