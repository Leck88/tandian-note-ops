#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文案自检：按小红书的实际规则给探店笔记打分，不过关就退回改。

检查维度（都是会真影响流量或违规的，不是凑数）：
  硬规则  标题≤20字 / 正文 300~500 字 / 标签 8~12 个
  合规    广告法极限词、导流词（微信/私信/代购/返现…）
  信息量  是否含 人均/价格、地址/交通、必点菜 —— 探店笔记的骨架
  可读性  emoji 数量、句子长度、空话密度、重复句
  配图    成品张数（读 manifest.json）

用法：
  python check_copy.py --dir ./output/2026-12-23/某店
  python check_copy.py --file ./note.txt --min-score 80

note.txt 约定格式（越简单越好写）：
  # 标题
  正文……
  #标签1 #标签2
"""

from common import *  # noqa: F401,F403

import re
import argparse

ensure_runtime(["PIL"])

# 广告法极限词（命中即不通过）
FORBIDDEN_AD = [
    "最好吃", "最正宗", "最便宜", "最顶级", "第一名", "全国第一", "全网第一",
    "顶级", "极致", "绝无仅有", "独一无二", "销量冠军", "国家级", "特级",
    "纯天然", "100%", "绝对好吃", "史无前例", "万能", "最牛", "天花板",
]
# 平台导流词（小红书限流重点）
FORBIDDEN_LEAD = [
    "微信", "VX", "vx", "加v", "私信我", "代购", "返现", "刷单", "好评返现",
    "扫码", "二维码", "联系方式", "电话", "wx", "QQ群",
]
# 无信息量的空话（堆多了就是 AI 味）
EMPTY_PHRASES = [
    "非常好吃", "超级好吃", "太好吃了", "yyds", "绝了", "爱了爱了",
    "值得一试", "不容错过", "必打卡", "宝藏店铺", "真的绝", "无敌",
]
_NUM = r"(\d+|[一二两三四五六七八九十半]+)"
# 价格必须带具体数字，否则"人均："这种空标签会被当成已填写
# "块"要单独处理：它是货币单位也是量词，"多吃一块就习惯了""分你一块"会被误判成
# 价格，导致"人均【待填】"的稿子被判"人均有"。所以"块"分支排除以"一"开头的数字
# （"十一块""五十块"仍可命中，因为首字符不是"一"）。
PRICE_PAT = (r"((人均|客单价?|价格)\s*[：:]?\s*" + _NUM + r")"
             r"|([¥￥]\s*" + _NUM + r")"
             r"|(" + _NUM + r"\s*(?:元|块钱))"
             r"|((?!一)[\d一二两三四五六七八九十半]+\s*块)")
# 地址必须带门牌号/楼层/地铁口，单字"路""道""街"会把"味道"误判成地址。
# 路名还要求后面跟数字/号/口/标点或行尾——否则"粤菜路子""按这个思路点"
# 里的"路"会被当成路名，把"缺地址"判成"有地址"。
ADDR_PAT = (r"(\d+\s*号|\d+\s*[层楼]"
            r"|(?!(?:思路|菜路|套路|门路|活路|死路|出路|退路|后路|顺路|绕路|赶路"
            r"|带路|问路|迷路|跑路|一路|半路|老路))[\u4e00-\u9fa5]{2,8}"
            r"(?:路|街|大道|大街)(?=\s*\d|\s*号|\s*[东南西北]?\s*(?:口|段|附近|旁边|边)"
            r"|[，。、；：！？)）\n]|$)"
            r"|地铁\s*\d*\s*号线?[\u4e00-\u9fa5A-Z]?口?|步行\s*\d+\s*分钟)")
DISH_PAT = r"(必点|推荐|招牌|一定要点|来了就点|锅底|牛|虾|蟹|鸡|鱼|饭|面|汤|饺|酥|甜品|点心)"
# 未填占位：模板里的【待填】/{{店名}} 等，必须先剥离再判断信息量，
# 否则"人均：【待填】"会因为含"人均"二字被判为已填写，等于放水。
PLACEHOLDER_PAT = r"(【[^】]{0,40}】|\[[^\]]{0,40}\]|\{\{[^}]{0,40}\}\}|待填|TODO|XXX+|XX店|某某店)"


def parse_note(text):
    """解析 note.txt：首行 # 标题，末尾连续 #标签 行，其余为正文。"""
    lines = [l.rstrip() for l in text.strip().splitlines()]
    title, body_lines, tags = "", [], []

    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines):
        first = lines[i].strip()
        if first.startswith("#"):
            title = first.lstrip("#").strip()
            i += 1
        elif first.startswith("标题"):
            title = re.sub(r"^标题[：:]\s*", "", first)
            i += 1
        else:
            title = first
            i += 1

    rest = [l for l in lines[i:]]
    for l in rest:
        stripped = l.strip()
        if not stripped:
            body_lines.append("")
            continue
        if stripped.startswith("#") and not stripped.startswith("##"):
            parts = re.findall(r"#[^\s#]+", stripped)
            # 整行都是标签才算标签行
            if parts and len("".join(parts)) >= len(stripped.replace(" ", "")) * 0.85:
                tags += [p.lstrip("#") for p in parts]
                continue
        body_lines.append(l)

    body = "\n".join(body_lines).strip()
    return title, body, tags


def count_cjk(s):
    return len(re.sub(r"\s", "", s))


def main():
    ap = argparse.ArgumentParser(description="探店笔记文案自检")
    ap.add_argument("--dir", default="", help="店铺目录（读 note.txt + manifest.json）")
    ap.add_argument("--file", default="", help="直接指定文案文件")
    ap.add_argument("--min-score", type=float, default=80.0, help="通过线（默认 80）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 结果")
    args = ap.parse_args()

    path = args.file or (os.path.join(args.dir, "note.txt") if args.dir else "")
    if not path or not os.path.isfile(path):
        print("[错误] 找不到文案文件：%s" % path)
        return 1

    with open(path, encoding="utf-8") as f:
        title, body, tags = parse_note(f.read())

    d = args.dir or os.path.dirname(os.path.abspath(path))
    manifest = read_json(os.path.join(d, "manifest.json"), {}) or {}
    n_img = len(manifest.get("outputs") or [])

    checks, score, deducts, hards = [], 100.0, [], []

    def add(name, ok, detail, penalty=0.0, warn=False, hard=False):
        """hard=True 表示"分数再高也不能过"的硬伤（合规、骨架缺失、风格全无）。"""
        nonlocal score
        checks.append({"name": name, "ok": ok, "detail": detail})
        if not ok:
            if warn:
                deducts.append((name, detail, penalty * 0.4))
            else:
                score -= penalty
                deducts.append((name, detail, penalty))
            if hard:
                hards.append((name, detail))

    # ---- 标题 ----
    tl = count_cjk(title)
    add("标题长度", 1 <= tl <= 20, "%d 字%s" % (tl, "" if tl <= 20 else "（超 20 字会被截断）"), 8, hard=True)

    # ---- 正文长度 ----
    bl = count_cjk(body)
    add("正文长度", 300 <= bl <= 600, "%d 字" % bl, 12 if bl < 200 else 5)

    # ---- 标签 ----
    nt = len(tags)
    add("标签数量", 8 <= nt <= 15, "%d 个" % nt, 8 if nt < 6 else 3)

    # ---- 合规：广告法 ----
    hit_ad = [w for w in FORBIDDEN_AD if w in body or w in title]
    add("广告法禁词", not hit_ad, "命中：%s" % "、".join(hit_ad) if hit_ad else "无", 25, hard=True)

    # ---- 合规：导流 ----
    hit_lead = [w for w in FORBIDDEN_LEAD if w in body or w in title]
    add("导流敏感词", not hit_lead, "命中：%s" % "、".join(hit_lead) if hit_lead else "无", 20, hard=True)

    # ---- 信息量 ----
    ph = list(dict.fromkeys(re.findall(PLACEHOLDER_PAT, body)))
    core = re.sub(PLACEHOLDER_PAT, "", body)  # 剥离占位再判，防止【待填】冒充真实内容
    ph_detail = ("命中：%s" % "、".join(ph))[:70] if ph else "无"
    add("占位未填", not ph, ph_detail, 15, hard=True)

    def info_detail(ok_word, miss_word, pat):
        if re.search(pat, core):
            return ok_word
        return miss_word + ("（%d 处占位未填）" % len(ph) if ph else "")

    add("人均/价格", bool(re.search(PRICE_PAT, core)),
        info_detail("有", "缺（探店笔记没人均=没参考价值）", PRICE_PAT), 10, hard=True)
    add("地址/交通", bool(re.search(ADDR_PAT, core)),
        info_detail("有", "缺（建议补到路/号/地铁级）", ADDR_PAT), 8, hard=True)
    add("必点菜", bool(re.search(DISH_PAT, core)),
        info_detail("有", "缺（没有具体菜名，读者记不住）", DISH_PAT), 8, hard=True)

    # ---- 可读性 ----
    n_emoji = len(re.findall(
        "[\U0001F300-\U0001FAFF\u2600-\u27BF]", body))
    add("emoji 数量", 2 <= n_emoji <= 12, "%d 个" % n_emoji, 4, warn=True, hard=True)

    sents = [s for s in re.split(r"[。！？!?\n]+", body) if count_cjk(s) > 0]
    long_s = [s for s in sents if count_cjk(s) > 45]
    add("句子长度", len(long_s) <= max(1, len(sents) // 5),
        "%d/%d 句超 45 字" % (len(long_s), len(sents)), 5, warn=True)

    empty_hits = sum(body.count(p) for p in EMPTY_PHRASES)
    add("空话密度", empty_hits <= 3, "%d 处" % empty_hits, 6, warn=True)

    dup = [s for s in set(sents) if sents.count(s) > 1 and count_cjk(s) > 6]
    add("重复句", not dup, "%d 处" % len(dup) if dup else "无", 6)

    # ---- 配图 ----
    if manifest:
        add("配图张数", 3 <= n_img <= 9,
            "%d 张%s" % (n_img, "" if 3 <= n_img <= 9 else "（小红书 1~9 张，建议 6~9）"), 8)
    else:
        checks.append({"name": "配图张数", "ok": None, "detail": "未找到 manifest.json，跳过"})

    score = max(0.0, min(100.0, score))
    # 硬伤不参与打分，直接判不通过：合规词、骨架缺失、0 emoji 这类
    # "扣几分也还是没法发"的问题，靠分数拦不住
    passed = (score >= args.min_score and not hit_ad and not hit_lead
              and not hards)

    if args.json:
        print(json.dumps({
            "passed": passed, "score": round(score, 1),
            "title": title, "body_chars": bl, "tags": nt, "images": n_img,
            "checks": checks,
            "hard_issues": [{"item": n, "problem": dt} for n, dt in hards],
            "fix": [{"item": n, "problem": dt} for n, dt, _ in deducts],
        }, ensure_ascii=False, indent=2))
    else:
        banner("文案自检 | %s" % (title or "(无标题)"))
        for c in checks:
            mark = "OK " if c["ok"] else ("-- " if c["ok"] is None else "!! ")
            print("  [%s] %-10s %s" % (mark, c["name"], c["detail"]))
        print("\n得分 %.1f / 100   %s" % (score, "通过" if passed else "未通过"))
        if hards:
            print("\n硬伤（必须改，改完才能发）：")
            for n, dt in hards:
                print("  ✗ %s：%s" % (n, dt))
        hard_names = {n for n, _ in hards}
        soft = [(n, dt) for n, dt, _ in deducts if n not in hard_names]
        if soft:
            print("\n建议优化：")
            for n, dt in soft:
                print("  · %s：%s" % (n, dt))
        if not passed and (hit_ad or hit_lead):
            print("\n[!] 有合规词命中，这条不能发。改掉再跑一次。")

    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
