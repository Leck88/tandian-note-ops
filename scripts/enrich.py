#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实体消歧：先搞清楚"这家店到底是什么店"，再去找图。

为什么必须有这一步（实测结论）：
  直接拿店名搜图会严重跑偏。例：搜"一楼一饭店"，Bing 把"一楼一"匹配成
  "一弄/一楼一套"这类建筑词，返回一堆上海老洋房、外滩夜景。
  而加上品类词搜"一楼一火锅饭店 港式茶餐厅"，返回的全是同一家店的复古港风实拍。
  反过来，加城市/分店名（"一楼一饭店 中关村店"）会让"中关村"抢走权重，
  搜出一堆街景和商场 —— 同样跑偏。

  所以正确顺序是：店名 → 网页搜索探明品类 → "店名 + 品类" 搜图。

产出：<dir>/entity.json，含
  full_name   最可能的完整店名（含分店）
  categories  识别出的品类词（按可信度排序）
  best_query  推荐用于搜图的词
  candidates  候选实体列表（供用户确认是不是这家店）

用法：
  python enrich.py --store "一楼一饭店(徐家汇店)"
  python enrich.py --store "某店" --city 北京 --category 火锅   # 手工指定，跳过推断
"""

from common import *  # noqa: F401,F403

import re
import html as H
import argparse
import urllib.parse
import urllib.request
import ssl

ensure_runtime(["PIL"])

ssl._create_default_https_context = ssl._create_unverified_context

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 餐饮品类词表：命中越多说明越明确。按"越具体越靠前"排序。
CATEGORIES = [
    # 菜系 / 地域
    "港式茶餐厅", "茶餐厅", "粤菜", "潮汕菜", "潮汕牛肉", "本帮菜", "上海菜",
    "川菜", "湘菜", "徽菜", "鲁菜", "淮扬菜", "江浙菜", "东北菜", "西北菜",
    "云南菜", "贵州菜", "新疆菜", "北京菜", "客家菜", "杭帮菜", "顺德菜",
    "日料", "日本料理", "寿司", "居酒屋", "烧鸟", "韩餐", "韩国料理",
    "泰餐", "泰国菜", "越南菜", "新加坡菜", "东南亚菜", "印度菜",
    "西餐", "意餐", "意大利菜", "法餐", "牛排", "披萨", "汉堡", "美式",
    # 业态
    "火锅", "串串香", "麻辣烫", "冒菜", "烤肉", "烧烤", "小龙虾", "烤鱼",
    "早茶", "点心", "dim sum", "面馆", "拉面", "米线", "米粉", "螺蛳粉",
    "馄饨", "饺子", "包子", "小笼", "生煎", "粥", "卤味", "卤煮", "烧腊",
    "烧鹅", "煲仔饭", "砂锅", "自助餐", "自助", "brunch", "bistro",
    "咖啡馆", "咖啡", "甜品", "蛋糕", "面包", "烘焙", "奶茶", "酒吧", "酒馆",
    "家常菜", "私房菜", "私厨", "宴席", "团餐", "融合菜", "创意菜", "素食", "轻食", "沙拉",
    # 单品大爆款：中国餐饮里最常见的"一店一菜"招牌，
    # 缺了它们会把川菜馆判成别的菜系（实测：太二酸菜鱼曾识别失败）
    "酸菜鱼", "水煮鱼", "烤鸭", "椰子鸡", "猪肚鸡", "潮汕牛肉火锅",
    "铁板烧", "寿喜烧", "炸鸡", "酸辣粉", "肠粉", "云吞", "汤包", "泡馍",
    "羊蝎子", "牛蛙", "牛杂", "卤鹅", "盐焗鸡", "白切鸡", "剁椒鱼头",
    "干锅", "钵钵鸡", "把子肉", "猪脚饭", "黄焖鸡", "麻辣香锅",
]

# 分店/商圈后缀，用于识别"同名不同店"
BRANCH_HINT = ["店", "分店", "旗舰店", "总店", "门店"]


def http_get(url, referer=None, timeout=15):
    hdr = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9",
           "Accept": "text/html,application/xhtml+xml,*/*"}
    if referer:
        hdr["Referer"] = referer
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def bing_web(query, timeout=15):
    """Bing 网页搜索，返回 [(title, snippet), ...]。"""
    url = "https://cn.bing.com/search?q=%s&ensearch=0" % urllib.parse.quote(query)
    body = http_get(url, referer="https://cn.bing.com/", timeout=timeout)
    text = H.unescape(body)

    titles = re.findall(r"<h2><a[^>]*>(.*?)</a>", text, re.S)
    titles = [re.sub(r"<[^>]+>", "", t).strip() for t in titles]

    snippets = re.findall(r'<p class="[^"]*b_lineclamp[^"]*"[^>]*>(.*?)</p>', text, re.S)
    if not snippets:
        snippets = re.findall(r"<p[^>]*>(.*?)</p>", text, re.S)
    snippets = [re.sub(r"<[^>]+>", "", s).strip() for s in snippets]

    pairs = []
    for i, t in enumerate(titles):
        if not t or len(t) < 3:
            continue
        snip = snippets[i] if i < len(snippets) else ""
        pairs.append((t, snip))
    return pairs


def split_name(store):
    """拆出主名与分店名。'一楼一饭店(徐家汇店)' -> ('一楼一饭店','徐家汇店')"""
    m = re.match(r"^(.+?)\s*[（(](.+?)[）)]\s*$", store)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return store.strip(), ""


def detect_categories(own_text, other_text=""):
    """从搜索结果识别品类词，返回按可信度排序的列表。

    加权逻辑（实测教训）：搜"太二酸菜鱼"时，抓到的行业新闻里顺带提到"西北菜"，
    若对全量文本平等计数，会把川菜馆判成西北菜。
    所以只在"标题含店名"的结果里高权重统计，其余结果降权作补充。
    """
    if not own_text.strip():
        # 一条都没提到店名，只能退化成全量统计
        own_text, other_text = other_text, ""

    scores = {}
    for c in CATEGORIES:
        n_own, n_other = own_text.count(c), other_text.count(c)
        if n_own or n_other:
            scores[c] = n_own * 10 + n_other

    # 去掉被更长词包含的短词（有"港式茶餐厅"就不再单列"茶餐厅"）
    pruned = {}
    for k in sorted(scores, key=lambda x: -len(x)):
        if any(k != o and k in o for o in pruned):
            continue
        pruned[k] = scores[k]
    return sorted(pruned, key=lambda x: (-pruned[x], -len(x)))


def detect_full_name(store, titles):
    """从搜索结果标题里找出与输入店名最匹配的完整名（可能带分店）。"""
    main, _ = split_name(store)
    best, best_score = "", 0
    for t in titles:
        t = re.sub(r"[【】\[\]|｜_—].*$", "", t).strip()
        if main and main in t and len(t) <= len(main) + 14:
            score = 100 - abs(len(t) - len(main)) + (10 if "店" in t else 0)
            if score > best_score:
                best, best_score = t, score
    return best or main


def main():
    ap = argparse.ArgumentParser(description="识别店铺实体，产出推荐搜图词")
    ap.add_argument("--store", required=True, help="店名")
    ap.add_argument("--out", default="./output")
    ap.add_argument("--city", default="", help="已知城市，会用于确认候选（不进搜图词）")
    ap.add_argument("--category", default="", help="手工指定品类，跳过推断")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    d = store_dir(args.out, args.store)
    ensure_dir(d)
    main_name, branch = split_name(args.store)

    banner("实体消歧 | %s" % args.store)
    print("主名: %s   分店: %s" % (main_name, branch or "(无)"))

    # 多角度探测，汇总文本
    probe_queries = [main_name, "%s 餐厅" % main_name, "%s 怎么样" % main_name]
    all_titles, all_text, _pairs_seen = [], [], []
    for q in probe_queries:
        try:
            pairs = bing_web(q)
            for t, s in pairs:
                all_titles.append(t)
                all_text.append(t + " " + s)
                _pairs_seen.append((t, s))
            if not args.quiet:
                print("  [搜索] %-22s 命中 %d 条" % (q[:22], len(pairs)))
        except Exception as e:
            if not args.quiet:
                print("  [搜索] %-22s 失败 %s" % (q[:22], type(e).__name__))

    # 分两桶文本：提到店名的（可信）/ 没提到的（可能是无关文章）
    own_chunks, other_chunks = [], []
    for t, s in _pairs_seen:
        line = t + " " + s
        (own_chunks if main_name and main_name in t else other_chunks).append(line)
    blob = " ".join(own_chunks + other_chunks)

    # 品类
    if args.category:
        cats = [c.strip() for c in re.split(r"[,，/、]", args.category) if c.strip()]
    else:
        cats = detect_categories(" ".join(own_chunks), " ".join(other_chunks))
        # 店名自带品类词时，这是最强的信号，直接提到最前
        named = [c for c in CATEGORIES if c in main_name]
        named.sort(key=len, reverse=True)
        # 同样去掉被更长词包含的短词（"潮汕牛肉火锅" 命中就不再单列 "火锅"）
        named = [c for c in named
                 if not any(c != o and c in o for o in named)]
        if named:
            cats = named + [c for c in cats if c not in named]
        cats = cats[:4]

    full = detect_full_name(args.store, all_titles)

    # 推荐搜图词：店名 + 前两个品类。刻意不加城市/分店名（会污染结果）
    if cats:
        best_query = "%s %s" % (main_name, " ".join(cats[:2]))
    else:
        best_query = main_name

    # 候选实体（给用户确认用）
    cands, seen = [], set()
    for t in all_titles:
        t = re.sub(r"<[^>]+>", "", t).strip()
        if not t or t in seen or len(t) > 46:
            continue
        if main_name and main_name not in t:
            continue
        seen.add(t)
        cands.append(t)

    result = {
        "input": args.store,
        "full_name": full,
        "branch": branch,
        "city": args.city,
        "categories": cats,
        "best_query": best_query,
        "candidates": cands[:8],
        "warnings": [],
    }

    # 风险提示：品类没识别出来，或者候选里有明显不同城市的同名店
    if not cats:
        result["warnings"].append(
            "没识别出品类词，搜图容易跑偏。建议用 --category 手工指定，如 --category 火锅")
    cities = ["北京", "上海", "广州", "深圳", "杭州", "成都", "重庆", "西安", "南京", "武汉"]
    hit_cities = {c for c in cities if c in blob}
    if len(hit_cities) >= 2:
        result["warnings"].append(
            "搜索结果里出现多个城市（%s），可能存在同名不同店，请确认要写哪一家"
            % "/".join(sorted(hit_cities)))
    if branch and branch not in blob:
        result["warnings"].append(
            "输入的分店「%s」在搜索结果里没出现，可能该分店不存在或名称有误" % branch)

    write_json(os.path.join(d, "entity.json"), result)

    print("\n品类识别: %s" % ("、".join(cats) if cats else "(未识别)"))
    print("完整店名: %s" % full)
    print("推荐搜图: %s" % best_query)
    if cands:
        print("\n候选实体（前 5）：")
        for c in cands[:5]:
            print("  · %s" % c)
    if result["warnings"]:
        print("\n[提示]")
        for w in result["warnings"]:
            print("  ! %s" % w)
    print("\n[清单] %s" % os.path.join(d, "entity.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
