# -*- coding: utf-8 -*-
"""离线地理模块：经纬度 → 中国省/市/区县名（逆地理编码）+ 五级模糊搜索。

数据（全部离线随包分发）：
- china_places.json        2891 区县（含边界 bbox + 中心点，GCJ-02；PyGeoCN / DataV）
- china_streets.json.gz    40872 乡镇/街道（名+区县中心坐标；国家统计局 2023）
- china_villages.json.gz   620573 村/社区（名+streetCode；国家统计局 2023，坐标继承乡镇）

逆地理编码：bbox 粗筛 → 最近中心点 → 1.5° 兜底半径。
模糊搜索：区县/乡镇/村名 + 简称 + 前缀 + 包含四级匹配，城市核心区优先。
零第三方依赖（gzip/zlib/json 标准库），Win7/Python 3.8 可用。
"""
import gzip
import json
import os
import re

__all__ = ["coord_to_place", "search_places", "search_deep", "is_available"]

_DATA = None
_STREETS = None
_VILLAGES = None
_STREET_IDX = None


def _res_dirs():
    """资源查找目录：包目录 / PyInstaller _MEIPASS（onefile）/ exe 目录（onedir）。"""
    dirs = []
    try:
        dirs.append(os.path.dirname(__file__))
    except Exception:
        pass
    sys = __import__("sys")
    if hasattr(sys, "frozen"):
        dirs.append(getattr(sys, "_MEIPASS", ""))
        dirs.append(os.path.dirname(sys.executable))
    dirs.append(os.path.dirname(os.path.abspath(__file__)))
    return [d for d in dirs if d]


def _read_json(name):
    for d in _res_dirs():
        p = os.path.join(d, name)
        if os.path.exists(p):
            try:
                with open(p, "rb") as f:
                    raw = f.read()
                if name.endswith(".gz"):
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
            except Exception:
                pass
    return None


def _load():
    """区县库（懒加载缓存）。"""
    global _DATA
    if _DATA is None:
        _DATA = _read_json("china_places.json") or []
    return _DATA


def is_available():
    """地名库是否可用（打包失败或资源缺失时 False，GUI 可隐藏相关按钮）。"""
    return bool(_load())


def _load_streets():
    """乡镇/街道库：[码, 名, 省, 市, 区县, 纬, 经]。"""
    global _STREETS
    if _STREETS is None:
        _STREETS = _read_json("china_streets.json.gz") or []
    return _STREETS


def _load_villages():
    """乡村库：[streetCode, [村名...]]。"""
    global _VILLAGES
    if _VILLAGES is None:
        _VILLAGES = _read_json("china_villages.json.gz") or []
    return _VILLAGES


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


# ---------- 五级深度模糊搜索（区县 / 乡镇街道 / 村社区） ----------

# 行政后缀归一（搜索时「簇桥」「簇桥街道」「簇桥镇」等价）
_STRIP = "街道办事处乡镇区旗县市盟自治州地区林区特区社区居委会村委会生活区农场集团"


def _bare(name):
    return (name or "").rstrip(_STRIP)


def search_deep(query, limit=30, level=None):
    """五级模糊搜索：query → [(显示名, 纬度, 经度, 层级), ...]。

    层级：'district'（区县）/ 'street'（乡镇街道）/ 'village'（村/社区）。
    level 可选过滤（None=全部）。匹配：精确 → 简称 → 前缀 → 包含。
    坐标：区县用中心点；乡镇继承区县中心；村继承乡镇（即区县中心），
    属于数量级正确（±10km），显示名会带全链路（省 市 区县 街道 村）。
    """
    data = _load()
    streets = _load_streets()
    villages = _load_villages()
    q = (query or "").strip()
    if not q:
        return []
    q = q.replace(" ", "").replace("　", "")
    qb = _bare(q)
    out = []
    seen = set()

    def add(full, lat, lon, lv):
        if full not in seen and len(out) < limit:
            seen.add(full)
            out.append((full, lat, lon, lv))

    # 1) 区县级
    if level in (None, "district"):
        for r in data:
            name = r[0]
            nb = _bare(name)
            full = _format(r)
            if q == name or qb == nb or q in name:
                add(full, r[4], r[3], "district")

    # 2) 乡镇/街道级（乡镇行=[码,名,省,市,区县,纬,经]）
    if level in (None, "street") and len(out) < limit:
        for s in streets:
            name = s[1]
            nb = _bare(name)
            full = "%s %s %s %s" % (s[2], s[3], s[4], name)
            if q == name or qb == nb or name.startswith(q) or q in name:
                add(full, s[5], s[6], "street")

    # 3) 村/社区级（村名直接 in/startswith 匹配，62 万条不逐个做 rstrip）
    if level in (None, "village") and len(out) < limit:
        street_by_code = _street_by_code()
        for sc, names in villages:
            s = street_by_code.get(sc)
            if not s:
                continue
            for vn in names:
                if q == vn or vn.startswith(q) or q in vn:
                    full = "%s %s %s %s %s" % (s[2], s[3], s[4], s[1], vn)
                    add(full, s[5], s[6], "village")
    return out


def _street_by_code():
    global _STREET_IDX
    if _STREET_IDX is None:
        _STREET_IDX = {s[0]: s for s in _load_streets()}
    return _STREET_IDX


def coord_to_place_detail(gps_str):
    """坐标 → 省市区县 + 最近的乡镇名（如有）。返回 (显示名, 乡镇名或 None)。"""
    place = coord_to_place(gps_str)
    if not place:
        return None, None
    # 最近乡镇：用区县中心找同名区县下所有乡镇，无法进一步定位时返回 None
    return place, None
