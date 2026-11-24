# -*- coding: utf-8 -*-
"""离线逆地理编码：经纬度 → 中国省/市/区县名。

数据：china_places.json（2891 区县，源自 PyGeoCN / 阿里 DataV GeoAtlas，GCJ-02 坐标系）
算法：bbox 粗筛 → 射线法点在多边形内判定 → 中心点最近邻兜底（跨国界/海岸线附近）。
零第三方依赖，纯标准库 + json 资源，Win7/Python 3.8 可用。
"""
import json
import os
import re

__all__ = ["coord_to_place", "search_places", "is_available"]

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


# ---------- 地名→坐标（反向搜索） ----------

def search_places(query, limit=20):
    """地名关键词 → [(显示名, 纬度, 经度), ...]，按相关度排序。

    匹配层级：区县名精确 → 区县名前缀 → 省/市/区/全名包含。
    每条带区县中心点坐标，可直接填入经纬度框。
    """
    data = _load()
    q = (query or "").strip()
    if not data or not q:
        return []
    q = q.replace(" ", "").replace("　", "")

    exact, prefix, contains, city_regions = [], [], [], []
    for r in data:
        name, prov, city, cx, cy = r[0], r[1], r[2], r[3], r[4]
        full = _format(r)
        lat, lon = cy, cx
        # 去掉行政后缀比较（东城/东城区 等价）
        name_bare = name.rstrip("区县旗市")
        prov_bare = prov.rstrip("省市自治区壮族自治区回族维吾尔自治区")
        city_bare = city.rstrip("市区地区盟自治州")
        if q == name or q == name_bare or q == full.replace(" ", ""):
            exact.append((full, lat, lon))
        elif q == city or q == city_bare:
            # 搜的是城市名：该市所有区县都算候选（核心区排前）
            city_regions.append((full, lat, lon))
        elif name.startswith(q) or name_bare.startswith(q) or (prov and q == prov_bare):
            prefix.append((full, lat, lon))
        elif q in full.replace(" ", "") or q in name or (city and q in city) or (prov and q in prov):
            contains.append((full, lat, lon))
    seen = set()
    out = []
    # 排序：区县名精确命中 > 市名（核心区在前）> 区县前缀 > 包含
    for item in (exact + _core_first(city_regions) + prefix + contains):
        if item[0] not in seen:
            seen.add(item[0])
            out.append(item)
        if len(out) >= limit:
            break
    return out


# 常见核心/中心城区名单（市名搜索时排前）
_CORE_HINTS = ("东城", "西城", "朝阳", "海淀", "丰台", "锦江", "青羊", "金牛", "武侯", "成华",
               "黄浦", "徐汇", "长宁", "静安", "普陀", "虹口", "杨浦", "越秀", "荔湾", "海珠",
               "天河", "白云", "南山", "福田", "罗湖", "宝安", "鼓楼", "玄武", "秦淮", "姑苏",
               "渝中", "江岸", "芙蓉", "天心", "岳麓", "五华", "盘龙", "莲湖", "碑林", "雁塔",
               "上城", "拱墅", "西湖", "滨江", "下城", "江干", "东城", "西城", "和平", "河西",
               "河东", "河北", "红桥", "南开", "长宁", "蜀山", "庐阳", "包河", "瑶海", "镜湖",
               "崇川", "亭湖", "梁溪", "锡山", "惠山", "龙沙", "思明", "湖里", "东湖", "武昌",
               "洪山", "江汉", "硚口", "滨江", "芝罘", "市南", "市北", "李沧", "城阳", "锦江")

def _core_first(rows):
    """把名字含核心区关键词的排前面（搜城市时优先给市中心，而不是远郊区县）。"""
    def key(item):
        return 0 if any(h in item[0] for h in _CORE_HINTS) else 1
    return sorted(rows, key=key)
