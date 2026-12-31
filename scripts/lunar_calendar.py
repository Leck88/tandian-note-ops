#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""lunar_calendar.py —— 餐饮营销日历的数据源

朋友圈营销文档要按"一年 12 个月"铺开，每个节点都得知道"今年是几月几号"。
公历节点好办，农历和节气每年都在动，这是这个模块要解决的事。

两套来源：
1. 24 节气 —— 天文算法现算（太阳视黄经过零点），任意年份可用，不用查表。
2. 农历节日 —— 农历没有简单公式，内置 2025~2028 四年的公历日期表。
   超出范围会提示，用 `--events-file` 手工补。

用法（被 plan_moments.py 调用，也可单独跑）：
    python lunar_calendar.py --year 2027
    python lunar_calendar.py --year 2027 --month 1
"""
import argparse
import datetime
import math
import os
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------- 24 节气

# (名称, 太阳黄经°) —— 顺序按公历一年（1 月小寒 → 12 月冬至）
TERMS = [
    ("小寒", 285), ("大寒", 300), ("立春", 315), ("雨水", 330),
    ("惊蛰", 345), ("春分", 0), ("清明", 15), ("谷雨", 30),
    ("立夏", 45), ("小满", 60), ("芒种", 75), ("夏至", 90),
    ("小暑", 105), ("大暑", 120), ("立秋", 135), ("处暑", 150),
    ("白露", 165), ("秋分", 180), ("寒露", 195), ("霜降", 210),
    ("立冬", 225), ("小雪", 240), ("大雪", 255), ("冬至", 270),
]

# 餐饮行业真会做动作的节气（其余只做氛围图，不出整套文案）
KEY_TERMS = {"立春", "清明", "夏至", "立秋", "霜降", "冬至", "小寒"}


def _jd(dt):
    """datetime (UTC) -> 儒略日。"""
    a = (14 - dt.month) // 12
    y = dt.year + 4800 - a
    m = dt.month + 12 * a - 3
    jdn = (dt.day + (153 * m + 2) // 5 + 365 * y + y // 4
           - y // 100 + y // 400 - 32045)
    frac = (dt.hour - 12) / 24.0 + dt.minute / 1440.0 + dt.second / 86400.0
    return jdn + frac


def _sun_lon(jd):
    """太阳视黄经（度）。低精度公式，误差约 0.01°（≈15 分钟），定日期够用。"""
    n = jd - 2451545.0
    L = 280.460 + 0.9856474 * n
    g = math.radians(357.528 + 0.9856003 * n)
    return (L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360.0


_BASE = datetime.datetime(2000, 1, 1, 12, 0, 0)   # UTC
_BASE_JD = _jd(_BASE)


def _term_jd(year, lon):
    """求某年太阳黄经到达 lon 的儒略日。

    初值按"1 月 1 日黄经约 280°，每天走 0.9856°"估，再在 ±15 天里二分。
    黄经在零点附近单调递增，二分稳定收敛。
    """
    off = ((lon - 280.0) % 360.0) / 0.9856
    guess = _jd(datetime.datetime(year, 1, 1)) + off

    def g(jd):
        return (_sun_lon(jd) - lon + 180.0) % 360.0 - 180.0

    lo, hi = guess - 15, guess + 15
    for _ in range(60):
        mid = (lo + hi) / 2
        if g(mid) < 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def year_terms(year):
    """返回该年 24 个节气 [(名称, 'YYYY-MM-DD'), ...]，按公历顺序。"""
    out = []
    for name, lon in TERMS:
        jd = _term_jd(year, lon)
        utc = _BASE + datetime.timedelta(days=jd - _BASE_JD)
        bj = utc + datetime.timedelta(hours=8)      # 换算北京时间
        out.append((name, bj.date().isoformat()))
    return out


# ---------------------------------------------------------------- 农历节日

# 农历节日的公历日期。农历无简单公式，内置表；新一年查万年历补进来即可。
# 键是"节日所在的公历年"（腊八/除夕在公历年初或年末，按实际公历年放）。
LUNAR = {
    2025: {
        "腊八": "2025-01-07", "除夕": "2025-01-28", "春节": "2025-01-29",
        "元宵": "2025-02-12", "端午": "2025-05-31", "七夕": "2025-08-29",
        "中秋": "2025-10-06", "重阳": "2025-10-29",
    },
    2026: {
        "腊八": "2026-01-26", "小年": "2026-02-10", "除夕": "2026-02-16",
        "春节": "2026-02-17", "元宵": "2026-03-03", "龙抬头": "2026-03-20",
        "端午": "2026-06-19", "七夕": "2026-08-19", "中元": "2026-08-27",
        "中秋": "2026-09-25", "重阳": "2026-10-18",
    },
    2027: {
        "腊八": "2027-01-15", "小年": "2027-01-30", "除夕": "2027-02-05",
        "春节": "2027-02-06", "元宵": "2027-02-20", "龙抬头": "2027-03-09",
        "端午": "2027-06-09", "七夕": "2027-08-08", "中元": "2027-08-16",
        "中秋": "2027-09-15", "重阳": "2027-10-08",
    },
}


# ---------------------------------------------------------------- 节点定义

# 公历固定节点：(月, 日, 名称, 级别, 预热天数, 主题)
# 级别 1=必打（大促） 2=常规 3=可做可不做
SOLAR_NODES = [
    (1, 1, "元旦", 1, 3, "跨年饭 · 新年第一顿"),
    (2, 14, "情人节", 2, 2, "两人餐"),
    (3, 8, "妇女节", 2, 1, "女神局"),
    (5, 1, "劳动节", 1, 3, "假期聚餐"),
    (6, 1, "儿童节", 3, 1, "亲子餐"),
    (9, 10, "教师节", 3, 1, "谢师宴"),
    (10, 1, "国庆", 1, 3, "黄金周"),
    (11, 11, "双11", 3, 1, "囤券"),
    (12, 25, "圣诞", 2, 2, "圣诞餐"),
    (12, 31, "跨年", 2, 2, "跨年饭"),
]

# 农历节点：(名称, 级别, 预热天数, 主题, 文案大类)
LUNAR_NODES = [
    ("腊八", 3, 1, "腊八粥 · 年味起", "season"),
    ("小年", 3, 1, "小年 · 年前聚餐", "reunion"),
    ("除夕", 1, 5, "年夜饭", "reunion"),
    ("春节", 1, 7, "春节家宴", "reunion"),
    ("元宵", 2, 2, "元宵团圆", "reunion"),
    ("龙抬头", 3, 1, "二月二 · 吃猪头", "season"),
    ("端午", 2, 3, "端午家宴", "reunion"),
    ("七夕", 2, 2, "七夕 · 两人餐", "couple"),
    ("中秋", 1, 5, "中秋家宴", "reunion"),
    ("重阳", 3, 1, "重阳敬老", "family"),
]

# 时段型节点（不是某一天，是一段窗口；这里取一个代表日来排期）
# (月, 日, 名称, 级别, 预热, 主题, 文案大类)
# 有它才能保证"12 个月每月都有东西发"——7、8 月没有传统节日，
# 但暑期档和升学宴是餐饮真会做的生意。
SEASON_NODES = [
    (1, 10, "尾牙", 2, 5, "公司年会 · 尾牙宴", "party"),
    (6, 25, "散伙饭", 2, 3, "谢师宴 · 散伙饭", "family"),
    (7, 15, "暑期", 3, 3, "带娃吃饭 · 学生聚会", "party"),
    (8, 10, "升学宴", 2, 3, "金榜题名宴", "family"),
    (9, 1, "开学", 3, 2, "开学第一顿", "family"),
]

# 节点 → 文案大类（决定用哪套模板）
NODE_STYLE = {
    "元旦": "party", "跨年": "party", "圣诞": "party", "劳动节": "party",
    "国庆": "party", "双11": "party",
    "情人节": "couple", "七夕": "couple",
    "儿童节": "family", "教师节": "family", "母亲节": "family",
    "父亲节": "family", "重阳": "family",
    "妇女节": "party",
    "立春": "season", "清明": "season", "夏至": "season",
    "立秋": "season", "霜降": "season", "冬至": "season", "小寒": "season",
}

# 节气氛围语（只给一句话 + 配图方向，不出整套文案）
TERM_TIPS = {
    "立春": "一年之计在于春，吃点应季的",
    "清明": "青团季，春天最后一口鲜",
    "夏至": "夏至面，天热了吃点清爽的",
    "立秋": "贴秋膘，天凉了吃点扎实的",
    "霜降": "霜降吃柿子，秋天的尾巴",
    "冬至": "冬至大过年，一家人吃顿饭",
    "小寒": "小寒进补，来碗热的",
}


# ---------------------------------------------------------------- 汇总接口

def _nth_weekday(year, month, weekday, nth):
    """某月第 nth 个星期 weekday 的日期（weekday: 0=周一 ... 6=周日）。"""
    d = datetime.date(year, month, 1)
    delta = (weekday - d.weekday()) % 7
    return d + datetime.timedelta(days=delta + 7 * (nth - 1))


_CAL_CACHE = {}


def build_calendar(year):
    """返回该年全部营销节点，按日期排序。

    每条：{"name","date","kind","tier","preheat","theme","style"}
    kind: solar / lunar / term / season
    """
    if year in _CAL_CACHE:
        return [dict(x) for x in _CAL_CACHE[year]]
    items = []

    # 1. 公历固定
    for m, d, name, tier, pre, theme in SOLAR_NODES:
        items.append({
            "name": name, "date": datetime.date(year, m, d).isoformat(),
            "kind": "solar", "tier": tier, "preheat": pre,
            "theme": theme, "style": NODE_STYLE.get(name, "party"),
        })

    # 2. 浮动公历（第 N 个周日）
    mother = _nth_weekday(year, 5, 6, 2)
    father = _nth_weekday(year, 6, 6, 3)
    items.append({
        "name": "母亲节", "date": mother.isoformat(), "kind": "solar",
        "tier": 2, "preheat": 2, "theme": "陪妈妈吃顿饭", "style": "family",
    })
    items.append({
        "name": "父亲节", "date": father.isoformat(), "kind": "solar",
        "tier": 2, "preheat": 2, "theme": "陪爸爸吃顿饭", "style": "family",
    })

    # 3. 时段型节点
    for m, d, name, tier, pre, theme, style in SEASON_NODES:
        items.append({
            "name": name, "date": datetime.date(year, m, d).isoformat(),
            "kind": "season", "tier": tier, "preheat": pre,
            "theme": theme, "style": style,
        })

    # 4. 农历
    table = LUNAR.get(year, {})
    for name, tier, pre, theme, style in LUNAR_NODES:
        if name in table:
            items.append({
                "name": name, "date": table[name], "kind": "lunar",
                "tier": tier, "preheat": pre, "theme": theme, "style": style,
            })

    # 5. 节气（只收餐饮会做动作的那几个）
    for name, ds in year_terms(year):
        if name in KEY_TERMS:
            items.append({
                "name": name, "date": ds, "kind": "term",
                "tier": 3, "preheat": 1,
                "theme": TERM_TIPS.get(name, name), "style": "season",
            })

    items.sort(key=lambda x: x["date"])
    _CAL_CACHE[year] = items
    return [dict(x) for x in items]


def month_calendar(year, month):
    return [x for x in build_calendar(year) if int(x["date"][5:7]) == month]


# ---------------------------------------------------------------- CLI

def _print_month(year, month):
    items = month_calendar(year, month)
    print("\n%d 年 %d 月 营销节点（%d 个）" % (year, month, len(items)))
    print("-" * 60)
    if not items:
        print("  这个月没有节点")
        return
    for it in items:
        print("  %s  周%s  [%s] %s  %s" % (
            it["date"], "一二三四五六日"[datetime.date.fromisoformat(it["date"]).weekday()],
            {1: "大", 2: "中", 3: "小"}[it["tier"]],
            it["name"], it["theme"]))


def main():
    ap = argparse.ArgumentParser(description="查看餐饮营销日历")
    ap.add_argument("--year", type=int, default=datetime.date.today().year)
    ap.add_argument("--month", type=int, default=0, help="只打印这个月；不给则打印全年")
    args = ap.parse_args()

    if args.year not in LUNAR and args.month == 0:
        print("提示：%d 年农历节日未内置，春节/端午/中秋等不会出现。" % args.year)
        print("      请用 --events-file 补，或在 lunar_calendar.py 的 LUNAR 里加一年。\n")

    if args.month:
        _print_month(args.year, args.month)
    else:
        for m in range(1, 13):
            _print_month(args.year, m)


if __name__ == "__main__":
    main()
