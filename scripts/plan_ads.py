#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""plan_ads.py —— 生成门店的推广通投放方案

为什么需要这个：探店笔记解决"内容"，推广通解决"曝光"。但大部分商家开了
推广通就两个结果——要么全天均匀投放把钱烧在冷门时段，要么只投"客家菜"
这种大类词，跟全市几百家店抢，点一次三五块还不见得进店。

这个脚本做的事：把门店画像（品类/人均/商圈/座位/包厢/目标）翻译成一套
可执行的投放配置，包含关键词分层与出价、按小时的时段系数、人群与地域
定向、预算测算、首周排期、止损规则。

用法：
  # 最简：给几个关键参数
  python plan_ads.py --store "e格私厨" --category 客家菜 --city 深圳 \
      --district 西丽 --avg-price 93 --budget 200 --goal 宴请

  # 完整画像
  python plan_ads.py --profile store.json --out ./output

  # 只算预算，不生成方案
  python plan_ads.py --profile store.json --budget-only --budget 300

输出：
  ads_plan.md    给人看的方案（可直接发给老板/运营）
  ads_plan.json  给程序读的配置（关键词、时段、出价）

注意：出价与转化率是行业参考区间，不是平台承诺值。实际以推广通后台
的"建议出价"为准，方案里的数字用来定预算和判断值不值得投。
"""
import argparse
import json
import os
import re
from datetime import date

from common import banner, ensure_dir, write_json, store_dir  # noqa: E402


def today_str():
    return date.today().strftime("%Y-%m-%d")

# ---------------------------------------------------------------- 品类画像

# 每个品类的投放特征。数值来自公开行业观察与平台课程口径，
# 仅作基准，实际需用后台建议出价校准。
CATEGORY_PROFILES = {
    "正餐": {
        "label": "正餐（粤菜/客家菜/湘菜/川菜等）",
        "cpc": (2.0, 3.5),          # 单次点击成本区间
        "cvr": (0.04, 0.07),        # 点击→到店转化
        "lead_hours": 2.5,          # 饭点前几小时开始投放
        "lunch": (11, 13), "dinner": (17, 20),
        "weekend_lift": 1.25,
        "party": 2.5,               # 每单人数（朋友/家庭一起来）
        "keywords": ["客家菜", "粤菜", "家常菜", "私房菜"],
        "scene": ["商务宴请", "家庭聚餐", "公司聚餐", "生日聚餐"],
    },
    "宴请": {
        "label": "宴请型（包厢/团建/私房菜）",
        "cpc": (2.5, 4.5),
        "cvr": (0.05, 0.09),        # 决策人少、目标明确，转化反而高
        "lead_hours": 3.0,          # 宴请要提前一天订，预热更早
        "lunch": (10, 14), "dinner": (16, 21),
        "weekend_lift": 1.35,
        "party": 10,                # 宴请一单就是一桌，这是 ROI 差异的根源
        "keywords": ["私房菜", "客家菜", "包厢", "宴席"],
        "scene": ["公司团建", "团建聚餐", "商务宴请", "生日宴", "满月宴",
                  "年会场地", "带包厢的餐厅", "麻将包厢"],
    },
    "火锅": {
        "label": "火锅/烧烤",
        "cpc": (2.5, 4.0),
        "cvr": (0.04, 0.08),
        "lead_hours": 2.0,
        "lunch": (11, 13), "dinner": (17, 21),
        "weekend_lift": 1.30,
        "party": 3.5,
        "keywords": ["火锅", "串串", "烤肉", "自助餐"],
        "scene": ["朋友聚会", "情侣约会", "夜宵", "聚餐推荐"],
    },
    "快餐": {
        "label": "快餐/简餐/面馆",
        "cpc": (1.0, 2.0),
        "cvr": (0.05, 0.10),
        "lead_hours": 1.5,
        "lunch": (10, 13), "dinner": (17, 19),
        "weekend_lift": 0.90,       # 快餐周末反而靠外卖，到店客流下滑
        "party": 1.0,
        "keywords": ["快餐", "面馆", "盖饭", "工作餐"],
        "scene": ["附近午餐", "一个人吃", "性价比", "外卖"],
    },
    "咖啡甜品": {
        "label": "咖啡/甜品/饮品",
        "cpc": (1.2, 2.5),
        "cvr": (0.04, 0.08),
        "lead_hours": 1.0,
        "lunch": (10, 12), "dinner": (14, 18),   # 下午茶才是主场
        "weekend_lift": 1.15,
        "party": 1.5,
        "keywords": ["咖啡", "甜品", "下午茶", "蛋糕"],
        "scene": ["下午茶", "办公", "约会", "自习"],
    },
}

# 否定词：这些搜索词永远不该点到你身上
NEGATIVE_BASE = ["加盟", "转让", "招聘", "招工", "培训", "教程", "配方",
                 "做法", "外卖", "券", "优惠券", "批发", "供应商", "菜谱",
                 "图片", "装修", "视频"]

# 目标 → 策略倾向
GOAL_BIAS = {
    "拉新":   {"scene_weight": 1.0, "budget_new": 0.45, "note": "重点压低单客成本，多投长尾与场景词"},
    "宴请":   {"scene_weight": 1.4, "budget_new": 0.35, "note": "决策周期长，重点抢场景词，可接受更高 CPC"},
    "日常":   {"scene_weight": 0.8, "budget_new": 0.55, "note": "以品类+区域词为主，稳定日常客流"},
    "周末":   {"scene_weight": 1.1, "budget_new": 0.40, "note": "预算向周五晚至周日倾斜"},
}


def pick_profile(category, features=""):
    """品类 + 特征词 → 画像。宴请特征优先于基础品类。"""
    blob = (category or "") + " " + (features or "")
    if re.search(r"宴请|私房|私厨|包厢|包间|团建|宴席|年会", blob):
        return "宴请", CATEGORY_PROFILES["宴请"]
    if re.search(r"火锅|串串|烤肉|烧烤|自助", blob):
        return "火锅", CATEGORY_PROFILES["火锅"]
    if re.search(r"快餐|简餐|面|饭|小吃|米线|粉", blob):
        return "快餐", CATEGORY_PROFILES["快餐"]
    if re.search(r"咖啡|甜品|奶茶|饮品|蛋糕|烘焙", blob):
        return "咖啡甜品", CATEGORY_PROFILES["咖啡甜品"]
    return "正餐", CATEGORY_PROFILES["正餐"]


# ---------------------------------------------------------------- 关键词

# 预算在五层之间的分配比例。区域词和场景词占大头——前者最精准，
# 后者转化最高；品类词只用来撑量，不烧钱。
BUDGET_SPLIT = {"L1 品类词": 0.15, "L2 区域词": 0.35, "L3 场景词": 0.30,
                "L4 长尾词": 0.15, "L5 品牌词": 0.05}


def build_keywords(store, prof, goal, city, district, landmarks):
    """五层关键词包。每层给建议出价系数、匹配方式、理由。

    分层逻辑：
      L1 品类词  —— 量大、竞争最狠，只占性价比位，不抢第一位
      L2 区域词  —— 最精准，必投，是预算主力
      L3 场景词  —— 转化最高（决策已明确），出价可以溢价
      L4 长尾词  —— 长词 CPC 低、转化高，冷启动期靠它积累数据
      L5 品牌词  —— 自有品牌词低价防守，防止竞品截流
    """
    name = store.get("store", "本店")
    cat = store.get("category", "正餐")
    cpc_lo, cpc_hi = prof["cpc"]
    base = round((cpc_lo + cpc_hi) / 2, 1)
    bias = GOAL_BIAS.get(goal, GOAL_BIAS["拉新"])

    # L1
    l1 = list(prof["keywords"])[:3]
    # L2：区域 × 品类、区域 × 地标
    l2 = []
    for c in (prof["keywords"][:2] or [cat]):
        if district:
            l2.append("%s %s" % (district, c))
        if city and city != district:
            l2.append("%s %s" % (city, c))
    for lm in (landmarks or [])[:2]:
        l2.append("%s 美食" % lm)
        if prof["keywords"]:
            l2.append("%s %s" % (lm, prof["keywords"][0]))
    # L3：场景词，带地域修饰更像真人搜索
    l3 = []
    for s in prof["scene"]:
        l3.append(s)
        if district:
            l3.append("%s %s" % (district, s))
    # L4：长尾（≥5 字，转化好、便宜）
    # 注意：这里拼"N 人"必须用每单人数 party，不能用 seats——seats 是全场座位数，
    # 拼出"公司团建 120 人"这种词是错的，真人不会这么搜，还会拉低质量分。
    l4 = []
    party = int(round(prof.get("party") or 0))
    for s in prof["scene"][:4]:
        if party >= 6:
            l4.append("%s %d人" % (s, party))
        l4.append("%s 推荐" % s)
        l4.append("%s 哪家好" % s)
    if prof["keywords"]:
        l4.append("%s %s 好吃的" % ((district or city or ""), prof["keywords"][0]))
    # L5
    l5 = [name]
    short = re.sub(r"[（(].*?[）)]", "", name).strip()
    if short and short != name:
        l5.append(short)
    # 品牌词 × 场景词：搜"e格私厨 团建聚餐"的人已经认你了，低价精确守住，
    # 转化最高、CPC 最低，这是最便宜的一单。
    for s in prof["scene"][:2]:
        l5.append("%s %s" % (short or name, s))

    def pack(words, bid_ratio, match, why):
        out, seen = [], set()
        for w in words:
            # 后台关键词框不接受空格和英文括号。实测：带"西丽 私房菜"这类
            # 词整批粘贴，报"输入格式错误，不支持表情和特殊符号"。
            # 录入规范优先于搜索习惯——去掉空格后系统分词一样能匹配，
            # 但留着空格连提交都过不了。
            w = re.sub(r"[()（）\s]+", "", w or "")
            if not w or w in seen:
                continue
            seen.add(w)
            out.append({"word": w,
                        "bid": round(max(0.3, base * bid_ratio), 1),
                        "bid_max": round(max(0.5, cpc_hi * bid_ratio * 1.1), 1),
                        "match": match})
        return {"bid_ratio": bid_ratio, "why": why, "items": out[:16]}

    layers = [
        dict(name="L1 品类词", **pack(l1, 0.85, "广泛",
             "量大但竞争最狠。只占性价比位（列表第3/8位），不抢第一位——"
             "第一位 CPC 常是性价比位的 1.8~2.5 倍，进店率却只高一点。")),
        dict(name="L2 区域词", **pack(l2, 1.00, "广泛",
             "最该花钱的一层。搜\"西丽 客家菜\"的人已经想好了要去哪一带吃，"
             "距离近、到店率高，预算主力放这里。")),
        dict(name="L3 场景词", **pack(l3, round(1.2 * bias["scene_weight"], 2), "广泛",
             "转化最高的一层。搜\"团建聚餐\"\"生日宴\"的人需求明确、客单价高，"
             "可以出价比品类词高 20% 以上。")),
        dict(name="L4 长尾词", **pack(l4, 0.70, "广泛",
             "冷启动期的主力。长词（≥5字）点击成本通常比泛词低 15~20%，"
             "转化反而更高，用来快速跑出数据、喂算法学习。")),
        dict(name="L5 品牌词", **pack(l5, 0.30, "精确",
             "自有品牌词低价防守。不投的话，搜你店名的人会被竞品广告截走。"
             "带场景的品牌词（表里最后两条）是转化最高、CPC 最低的一档——"
             "搜到这一步的人已经在比价，只差临门一脚。")),
    ]

    # 若拿到了后台实价（--market-cpc，取"高于50%同行"那个数），用它锚定各层出价。
    # 品类经验值只能给出相对关系，绝对值必须让位给真实市场价——否则会出现
    # "方案算出 CPC 3 元、后台标你低于 50% 同行"的尴尬。
    market = float(store.get("market_cpc") or 0)
    if market > 0:
        # 系数 = 相对中位线的分位位置。品类词卡中位之下抢性价比位（第一位的
        # CPC 是中位的 1.8~2.5 倍，进店率却只高一点，不值得）；区域词卡中位，
        # 这是必拿的量；场景词抬到中位与 70 分位之间，团建宴请必须抢；
        # 长尾和品牌词竞争小，跟着抬就是白送钱。
        ANCHOR = {"L1 品类词": 0.87, "L2 区域词": 1.00, "L3 场景词": 1.30,
                  "L4 长尾词": 0.65, "L5 品牌词": 0.33}
        for lay in layers:
            k = ANCHOR.get(lay["name"])
            if not k:
                continue
            for it in lay["items"]:
                it["bid"] = round(max(0.3, market * k), 1)
                it["bid_max"] = round(max(0.5, market * k * 1.4), 1)
        base = round(market, 1)

    # 加权 CPC：按预算分配比例对各层出价加权，再乘 0.8（第二价格拍卖折扣）。
    # 这样预算测算和上面的出价表就是同一套数，不会出现"表里写 5.9、
    # 测算按 2.8 算"的自相矛盾。
    #
    # 注意：某些层可能为空（比如只传店名、没有区域词），此时必须按非空层的
    # 占比之和归一化，否则加权 CPC 会被系统性地算低，ROI 虚高。
    weighted, total_share = 0.0, 0.0
    for lay in layers:
        share = BUDGET_SPLIT.get(lay["name"], 0)
        lay["budget_share"] = share
        if not lay["items"]:
            lay["effective_share"] = 0.0
            continue
        total_share += share
        weighted += (sum(i["bid"] for i in lay["items"]) / len(lay["items"])) * share
    if total_share > 0:
        weighted = weighted / total_share
    # 归一化后的实际占比：预算表里各层金额加起来要正好等于日预算
    for lay in layers:
        lay["effective_share"] = (lay["budget_share"] / total_share
                                  if total_share and lay["items"] else 0.0)
    weighted_cpc = round(max(0.5, weighted * 0.8), 2)

    return {
        "base_cpc": base,
        "weighted_cpc": weighted_cpc,
        "layers": layers,
        "negative": list(NEGATIVE_BASE),
    }


# ---------------------------------------------------------------- 时段

def hour_weights(prof, goal, store):
    """24 小时权重表（0~1）。饭点前 2~3 小时开始起量，这是搜索行为决定的：
    人是在决定吃什么的那一刻去搜的，不是到店门口才搜。

    关键：预热只向前扩，不在饭点之后继续。否则午市和晚市两个 bump 会在
    下午撞在一起，把 14-16 点的真实低谷抹平，导致白白多花预算。
    """
    w = [0.0] * 24
    lh, ld = prof["lunch"], prof["dinner"]

    def bump(start, end, peak, spread):
        # 只从 start-spread 到 end，饭点结束后立刻回落
        for h in range(max(0, start - spread), min(23, end) + 1):
            if start <= h <= end:
                v = peak
            else:
                d = start - h
                v = peak * max(0.0, 1 - d / float(spread + 1))
            w[h] = max(w[h], v)

    bump(lh[0], lh[1], 0.85, 2)
    bump(ld[0], ld[1], 1.0, 3)

    # 宴请：老板和 HR 是下班后、晚上才看餐厅，决策时段要往后延
    if goal == "宴请":
        for h in (20, 21, 22):
            w[h] = max(w[h], 0.7)

    # 咖啡甜品：下午茶是主场
    if prof is CATEGORY_PROFILES["咖啡甜品"]:
        for h in range(14, 18):
            w[h] = max(w[h], 0.9)

    # 营业时段内保底 0.15（有人会提前很久搜，低价捡漏）
    open_h, close_h = store.get("open_hour"), store.get("close_hour")
    for h in range(24):
        if open_h is not None and h < open_h - 3:
            w[h] = 0.0
        elif close_h is not None and h > close_h:
            w[h] = 0.0
        elif w[h] == 0.0 and 9 <= h <= 21:
            w[h] = 0.15
    return [round(x, 2) for x in w]


def schedule_rows(prof, goal, store):
    """把权重表压成老板看得懂的时段段位，动态生成，不写死。

    之前手写死时段的坑：宴请型的 lunch(10-14) 和 dinner(16-21) 带 3 小时
    预热后会重叠，表里出现两行"14:00-16:00"，互相打架。
    """
    w = hour_weights(prof, goal, store)
    # 按权重分段：把连续同档的小时合并
    def band(v):
        if v >= 0.9:
            return "黄金"
        if v >= 0.65:
            return "高"
        if v >= 0.4:
            return "中"
        if v > 0:
            return "低"
        return "停"

    rows, cur, start = [], None, 0
    for h in range(24):
        b = band(w[h])
        if b != cur:
            if cur is not None:
                rows.append((start, h - 1, cur))
            cur, start = b, h
    rows.append((start, 23, cur))

    # 时段说明按目标差异化：宴请型午市是"订餐咨询"高峰，
    # 不是"人已到店"，说反了会误导投放。
    if goal == "宴请":
        note = {"黄金": "全天主力。宴请是提前订的，这时候是订餐咨询高峰",
                "高": "次高峰，正常出价",
                "中": "维持低出价，接漏",
                "低": "只留底价，不主动加价",
                "停": "停止投放"}
        factor = {"黄金": 1.0, "高": 0.8, "中": 0.5, "低": 0.3, "停": 0.0}
    else:
        note = {"黄金": "全天主力时段，正常出价",
                "高": "次高峰，正常出价",
                "中": "人已到店或已选好，搜索量降，降出价",
                "低": "流量低谷，只留底价捡漏",
                "停": "停止投放"}
        factor = {"黄金": 1.0, "高": 0.75, "中": 0.5, "低": 0.3, "停": 0.0}
    out = [{"range": "%02d:00-%02d:59" % (a, b), "band": c,
            "factor": factor[c], "note": note[c]} for a, b, c in rows]
    return out


def weekday_factor(goal, prof):
    """星期系数。周一~周四 1.0，周五 1.15，周六 1.25，周日 1.05。
    宴请型周五抬得更高——团建和商务宴请大多在这天晚上定。"""
    base = [1.0, 0.95, 0.95, 1.0, 1.15, 1.25, 1.05]  # 周一~周日
    if goal == "宴请":
        base[4] = 1.30
        base[5] = 1.40
    elif goal == "周末":
        base[5], base[6] = 1.45, 1.35
    elif goal == "日常":
        base[5], base[6] = 1.10, 1.00
    k = prof["weekend_lift"]
    for i in (5, 6):
        base[i] = round(base[i] * (k / 1.25), 2)
    return base


def render_heat(weights):
    """把 24 小时权重画成终端可读的热力条，老板一眼看得出该几点开。

    每格固定 2 字符宽，否则 ████ 和 ▓ 混排会让整条长度对不上标尺——
    24 小时 × 2 = 48 字符，正好配 12 个"两小时"刻度。
    """
    marks = [(0.9, "██"), (0.65, "▓▓"), (0.4, "▒▒"), (0.01, "··"), (0, "  ")]
    return "".join(next(c for th, c in marks if v >= th) for v in weights)


# ---------------------------------------------------------------- 预算测算

def calc_budget(store, prof, goal, budget, cpc=None):
    """预算 → 点击 → 到店单数 → 人数 → 营收 → ROI。

    两个必须说清的假设：
    1. 第二价格拍卖下，实际扣费 ≈ 出价的 0.75~0.85（不是你出多少扣多少），
       这里按 0.8 估算，避免把成本算高。
    2. **到店不是到"一个人"，是到"一单"**。宴请店来 1 单就是 10 人一桌，
       按人头算会把营收低估近十倍，进而误判 ROI、错杀值得投的店。

    cpc 由关键词层加权得出（见 build_keywords），保证预算表和出价表一致。
    """
    if cpc is None:
        cpc_lo, cpc_hi = prof["cpc"]
        cpc = round((cpc_lo + cpc_hi) / 2 * 0.8, 2)
    cvr_lo, cvr_hi = prof["cvr"]
    cvr = round((cvr_lo + cvr_hi) / 2, 3)
    price = float(store.get("avg_price") or 80)
    margin = float(store.get("margin") or 0.55)
    party = float(store.get("party_size") or prof.get("party", 2.5))

    def one(b, party_k=1.0, cvr_k=1.0):
        clicks = int(b / cpc) if cpc else 0
        orders = clicks * cvr * cvr_k
        guests = orders * party * party_k
        revenue = guests * price
        roi = (revenue * margin / b) if b else 0
        return {"day_budget": b, "clicks": clicks, "orders": round(orders, 1),
                "guests": int(round(guests)), "revenue": int(revenue),
                "roi": round(roi, 2),
                "order_value": int(round(party * party_k * price)),
                "cost_per_order": round(b / orders, 1) if orders else 0}

    plans = [one(x) for x in sorted({max(50, int(budget * 0.6)), budget,
                                     int(budget * 1.6)})]
    # 保守情景：每单人数和到店率各打七折。满桌、精准匹配是最理想情况，
    # 用它当预期会让老板过度乐观，必须给个下限。
    pessimistic = one(budget, party_k=0.7, cvr_k=0.7)
    return {"cpc_assumed": cpc, "cvr_assumed": cvr, "party": party,
            "avg_price": price, "margin": margin, "plans": plans,
            "pessimistic": pessimistic}


def health_check(store):
    """投放前体检。评分和内容不行的话，投广告等于花钱放大缺点。"""
    items = []
    score = float(store.get("score") or 0)
    reviews = int(store.get("reviews") or 0)
    photos = int(store.get("photos") or 0)
    items.append(("店铺评分", "%.1f" % score, score >= 4.5,
                  "≥4.5 才算过关。低于 4.2 转化率会明显下滑，"
                  "先把差评处理完再投。"))
    items.append(("点评数量", str(reviews), reviews >= 50,
                  "不足 50 条时，用户点进来看不到足够决策依据，"
                  "先把老客的点评攒起来。"))
    items.append(("店铺相册", "%d 张" % photos, photos >= 10,
                  "少于 10 张会被判定内容不完整，影响质量分，"
                  "也直接影响进店后的转化。"))
    blocked = [n for n, _v, ok, _r in items if not ok]
    return {"items": items, "blocked": blocked}


# ---------------------------------------------------------------- 渲染

def _price(store):
    """人均展示文案。有区间就显示区间（老板心里是一百多，不是 125），
    区间后面附上测算用的中值，避免"表里 125、文案里 100-150"两边对不上。"""
    pr = store.get("price_range")
    ap = store.get("avg_price") or 0
    if pr:
        return ("%s 元（测算按 %g 元）" % (pr, ap)) if ap else "%s 元" % pr
    return ("%g 元" % ap) if ap else "未填"


def render(store, prof_name, prof, goal, kw, hours, wfactor, money, health,
           plan_json_path=""):
    name = store.get("store", "本店")
    city = store.get("city", "")
    dist = store.get("district", "")
    price = _price(store)
    L = []
    A = L.append

    A("# %s · 推广通投放方案" % name)
    A("")
    A("> 生成时间 %s ｜ 品类画像：%s ｜ 目标：%s ｜ 人均：%s" %
      (today_str(), prof["label"], goal, price or "未填"))
    A("")

    # 0 体检
    A("## 一、投放前体检")
    A("")
    A("| 项目 | 现状 | 判断 | 说明 |")
    A("|---|---|---|---|")
    for n, v, ok, r in health["items"]:
        A("| %s | %s | %s | %s |" % (n, v, "通过" if ok else "**不通过**", r))
    A("")
    if health["blocked"]:
        A("**建议：先别急着投。** 未通过项：%s。广告买来的是点击，"
          "点进来留不住人的话，钱就白花了。" % "、".join(health["blocked"]))
    else:
        A("体检通过，可以开投。")
    A("")

    # 1 预算
    A("## 二、预算与预期")
    A("")
    A("测算假设：加权 CPC %.2f 元（按预算分配比例对各层出价加权，并已计入"
      "第二价格拍卖约 8 折的实际扣费）、点击到店率 %.1f%%、每单 %.1f 人、"
      "人均 %.0f 元、毛利率 %.0f%%。"
      % (money["cpc_assumed"], money["cvr_assumed"] * 100, money["party"],
         money["avg_price"], money["margin"] * 100))
    A("")
    A("| 日预算 | 日点击 | 到店单数 | 到店人数 | 单桌金额 | 预估营收 | ROI |")
    A("|---|---|---|---|---|---|---|")
    for p in money["plans"]:
        A("| %d 元 | %d 次 | %s 单 | %d 人 | %d 元 | %d 元 | %.1f |" %
          (p["day_budget"], p["clicks"], p["orders"], p["guests"],
           p["order_value"], p["revenue"], p["roi"]))
    A("")
    A("- ROI = 到店营收 × 毛利率 ÷ 广告花费。ROI 1.0 是不亏不赚的线。")
    ps = money["pessimistic"]
    A("- **保守情景**（每单人数和到店率各打七折）：日 %d 元 → %s 单 / %d 人 → "
      "营收 %d 元 → **ROI %.1f**。真实情况大概率落在这两行之间，"
      "按保守值判断要不要投。" %
      (ps["day_budget"], ps["orders"], ps["guests"], ps["revenue"], ps["roi"]))
    A("- **日预算别低于 100 元**，低于这个量级算法跑不出样本，"
      "学不动，一周下来数据全是噪音。")
    A("- 前 3~5 天是算法学习期，数据难看是正常的，别急着改出价。")
    if money["party"] >= 6:
        A("- 这行最关键的数是**每单 %.0f 人**。宴请店来 1 单就是一桌，"
          "单桌 %d 元，所以你能承受的点击成本比快餐店高得多——"
          "别拿同行\"点一次两块\"的标准来卡自己。"
          % (money["party"], int(money["party"] * money["avg_price"])))
    A("")

    # 2 关键词
    A("## 三、关键词与出价")
    A("")
    if store.get("market_cpc"):
        A("出价按你后台的实价锚定：以「高于 50%% 同行」的 %.1f 元为中位线，"
          "五层分别卡在中位线的 0.87~1.30 倍。加权后实际 CPC 约 %.2f 元——"
          "第二节预算测算用的就是这个数，两边对得上。" %
          (kw["base_cpc"], kw["weighted_cpc"]))
    else:
        A("基准 CPC %.1f 元，分五层按预算占比分配。加权后实际 CPC 约 %.2f 元——"
          "第二节预算测算用的就是这个数，两边对得上。**这是行业经验值，"
          "投前请用后台「高于50%%同行」的建议出价校准。**" %
          (kw["base_cpc"], kw["weighted_cpc"]))
    A("")
    base_b = money["plans"][1]["day_budget"]
    A("**日预算 %d 元的分配**（按标准档）：" % base_b)
    A("")
    A("| 层 | 占比 | 每日金额 | 目的 |")
    A("|---|---|---|---|")
    layer_purpose = {
        "L1 品类词": "撑量，让搜\"客家菜\"这种大类的人看到你",
        "L2 区域词": "精准获客，预算主力",
        "L3 场景词": "高转化，接宴请和团建咨询",
        "L4 长尾词": "冷启动积累数据，成本最低",
        "L5 品牌词": "防守，防止搜你店名的人被截走",
    }
    for lay in kw["layers"]:
        share = lay.get("effective_share", 0)
        if not lay["items"]:
            continue
        A("| %s | %.0f%% | %d 元 | %s |" %
          (lay["name"], share * 100, round(base_b * share),
           layer_purpose.get(lay["name"], "")))
    A("")
    for layer in kw["layers"]:
        if not layer["items"]:
            continue
        A("### %s（预算 %.0f%% ｜ 出价系数 %.2f）" %
          (layer["name"], layer.get("budget_share", 0) * 100, layer["bid_ratio"]))
        A("")
        A(layer["why"])
        A("")
        A("| 关键词 | 建议出价 | 上限 | 匹配 |")
        A("|---|---|---|---|")
        for it in layer["items"]:
            A("| %s | %.1f 元 | %.1f 元 | %s |" %
              (it["word"], it["bid"], it["bid_max"], it["match"]))
        A("")
    A("### 否定词")
    A("")
    A("必加，否则\"客家菜做法\"\"客家菜加盟\"这类搜索也会扣你钱：")
    A("")
    A("`%s`" % " / ".join(kw["negative"]))
    A("")
    A("每周从搜索词报告里捞新出现的高消耗无效词，加进否定词。")
    A("")

    # 3 时段
    A("## 四、时段策略")
    A("")
    A("**核心原则：人是在\"决定吃什么\"那一刻搜索的，不是站在店门口才搜。**")
    A("所以饭点前 %s 小时就要开始起量，饭点本身反而可以降。" %
      ("2~3" if prof["lead_hours"] >= 2 else "1~2"))
    A("")
    A("24 小时投放强度（██黄金 ▓▓高 ▒▒中 ··低 空白=不投）：")
    A("")
    A("```")
    A("00  02  04  06  08  10  12  14  16  18  20  22")
    A(render_heat(hours))
    A("```")
    A("")
    A("| 时段 | 建议出价系数 | 说明 |")
    A("|---|---|---|")
    for row in schedule_rows(prof, goal, store):
        A("| %s（%s） | %.1f | %s |" %
          (row["range"], row["band"], row["factor"], row["note"]))
    A("")
    A("**星期系数**（周一~周日）：`%s`" % " / ".join("%.2f" % x for x in wfactor))
    A("")
    if goal == "宴请":
        A("宴请型重点在**周五晚上和周六**——团建、商务宴请、生日宴基本都在这个"
          "时间段定下来。这两天的预算占比建议提到 55% 以上。")
    elif goal == "周末":
        A("周末型重点在**周六**，周五晚上适度预热即可。")
    else:
        A("日常型工作日和周末差别不大，按 6:4 分配即可。")
    A("")

    # 4 人群与地域
    A("## 五、人群与地域定向")
    A("")
    ap = store.get("avg_price") or 0
    # 价格带建议必须跟人均匹配。曾经不分档，人均 28 的快餐店也被建议
    # "定向中高消费人群"——开消费能力定向会把这价位的量砍掉八成，是反效果。
    if ap >= 100:
        band = "中高消费"
        tip = ("如果人均过百，一定要开「消费能力」定向，否则点进来一看价格就走，"
               "等于给平台交学费。")
    elif ap >= 60:
        band = "中档"
        tip = ("人均没过百，消费能力定向可选——开了转化更准，但会砍掉一部分量，"
               "冷启动期建议先不开，跑出数据再说。")
    else:
        band = "大众"
        tip = ("人均不到 60，**不要开**消费能力定向——会把这个价位的量砍掉八成。"
               "这价位的生意靠的是曝光量，不是精准度。")
    A("**价格带**：人均 %s → 定向「%s」人群，避开只看低价团购的用户。"
      % (_price(store), band))
    A(tip)
    A("")
    A("**地域**（按距离圈层）：")
    A("")
    A("| 圈层 | 覆盖 | 出价 | 理由 |")
    A("|---|---|---|---|")
    A("| 0~1km | 步行/骑车可达 | 1.2 | 最可能来，值得溢价 |")
    A("| 1~3km | 周边办公与住宅 | 1.0 | 主力圈层 |")
    A("| 3~5km | 同区 | 0.8 | 宴请型可以放宽到这里 |")
    A("| 5km 以上 | 跨区 | 0.0 | 除非是宴请店，否则不建议 |")
    A("")
    if goal == "宴请":
        A("宴请型可放宽到 8~10km——客人是开车来的，距离不是障碍，"
          "反而是\"有包厢\"\"能停车\"更重要。")
        A("")
    A("**人群标签建议**：")
    A("")
    A("- 商务宴请 / 团建：定向「企业白领」「中高级管理」，工作日晚间加权")
    A("- 家庭聚餐：定向「已婚有子女」，周末全天加权")
    A("- 生日宴：定向「近期有生日行为」，提前 7 天加权")
    A("")

    # 5 创意
    A("## 六、创意与落地页")
    A("")
    A("三套标题，分场景用（A/B 测试，保留 CTR 高的）：")
    A("")
    for i, t in enumerate(creative_titles(store, prof, goal), 1):
        A("%d. `%s`" % (i, t))
    A("")
    A("**卖点排序**（按转化贡献，从高到低）：")
    A("")
    for s in selling_points(store, prof):
        A("- %s" % s)
    A("")
    A("**落地页**：不要跳团购页。先跳**门店详情页**，让人看到环境、菜、评价，"
      "再引导到团购。直接跳促销页的转化率明显更低，因为用户还没建立信任。")
    A("")

    # 6 首周排期
    A("## 七、首周执行排期")
    A("")
    A("| 天 | 动作 | 观察 |")
    A("|---|---|---|")
    A("| D1 | 开 3 个计划：品类词、区域词、场景词。日预算按上表标准档 | 只看曝光和点击，不看转化 |")
    A("| D2-D3 | 不动出价。让算法跑完学习期 | 记录每个计划的 CTR |")
    A("| D4 | 关掉 CTR < 1% 的计划；场景词加价 10% | 看哪个计划在花钱不出量 |")
    A("| D5 | 加否定词（从搜索词报告捞） | 无效词通常占 20~30% 花费 |")
    A("| D6 | 周末前把预算提到 1.3 倍 | 周末是正餐的主战场 |")
    A("| D7 | 复盘：算 ROI、单个到店成本 | 决定下周加还是停 |")
    A("")

    # 7 止损
    A("## 八、止损与加码规则")
    A("")
    A("**加预算**：ROI > 2.5 且持续 3 天 → 日预算上调 30%，别一次翻倍"
      "（会打乱算法学习）。")
    A("")
    A("**砍计划**：连续 3 天 ROI < 1.5，或单个关键词 7 天内点击 > 50 次"
      "但到店 < 3 人 → 停掉或换词。")
    A("")
    A("**降出价**：CPC 实际扣费超过基准 1.5 倍，说明在跟高预算商家抢，"
      "把出价降 20% 换性价比位。")
    A("")
    A("**每周必看三个数**：")
    A("")
    A("1. 点击率（CTR）——低于 1% 是创意问题，换标题换主图")
    A("2. 到店转化率（CVR）——低于 3% 是落地页问题，检查价格和评价")
    A("3. 单个到店成本——超过人均的 30%，这笔投放不划算")
    A("")

    # 8 合规
    A("## 九、注意事项")
    A("")
    A("- 广告文案禁用「最」「第一」「顶级」等极限词，会被驳回")
    A("- 落地页信息必须与门店一致，套餐下架了要同步撤广告")
    A("- 不要刷评，查到会冻结推广账户且保证金不退")
    A("- 出价与转化率是行业参考值，**以后台「建议出价」为准**，"
      "本方案用来定预算和判断值不值得投")
    A("")
    if plan_json_path:
        A("---")
        A("")
        A("配置已写入 `%s`，可直接对照后台逐项设置。" % plan_json_path)
    return "\n".join(L)


def render_copy(store, kw, money):
    """生成「一键复制」版关键词清单（纯文本，不是 markdown）。

    为什么要单独出一份：后台的批量工具是文本框/表格，粘 markdown 表格进去
    会连竖线和表头一起粘进去。这里给两种块——
      纯词块（一行一个）→ 批量添加关键词
      词+价块（Tab 分隔）→ 粘进 Excel 两列，再整列贴回「批量修改出价」
    用 Tab 不用逗号：Excel 默认按 Tab 分列，逗号会被当成同一个单元格的内容。
    """
    name = store.get("store", "本店")
    L = []
    A = L.append
    A("=" * 58)
    A("%s · 推广通关键词（一键复制版）" % name)
    A("=" * 58)
    A("")
    A("怎么用：")
    A("  1. 每层一行、逗号分隔  -> 整行复制，粘进「批量添加」，粘完立刻改这一层的出价")
    A("  2. 最后的词+价两列表    -> 粘进 Excel 两列，再整列贴回「批量修改出价」")
    A("  3. 已经存在的词后台会自动跳过，不用先删再加")
    A("")
    A("注意：分层粘贴不是多余动作。批量添加时整批词是同一个出价，")
    A("      所以必须加完一层就改一层价，否则又变成 142 个词一个价。")
    A("")
    total = 0
    for lay in kw["layers"]:
        items = lay["items"]
        if not items:
            continue
        total += len(items)
        A("-" * 58)
        A("[%s]  %d 个词   出价 %.1f 元" % (lay["name"], len(items), items[0]["bid"]))
        A("-" * 58)
        # 后台批量添加框明确要求"词与词之间用逗号间隔"，一行一个会被当成
        # 一整条关键词。所以这里必须是单行逗号分隔。
        A(",".join(it["word"] for it in items))
        A("")

    # 新增词要跟已有五层去重：用户手填的节令词常常已经由场景模板生成过
    # （比如"年会场地"本来就在 L3 里），重复粘贴会让后台报错或加两遍。
    existing = set()
    for lay in kw["layers"]:
        for it in lay["items"]:
            existing.add(it["word"])
    adds = [w.strip() for w in (store.get("extra_keywords") or "").split(",") if w.strip()]
    adds = [w for w in adds if w not in existing]
    if adds:
        A("-" * 58)
        A("[新增词]  %d 个   出价建议 %.1f 元（场景词价）" % (
            len(adds), kw["layers"][2]["items"][0]["bid"] if kw["layers"][2]["items"] else 5.0))
        A("-" * 58)
        A(",".join(adds))
        A("")

    drops = [w.strip() for w in (store.get("drop_keywords") or "").split(",") if w.strip()]
    if drops:
        A("-" * 58)
        A("[删除词]  %d 个   过期或无效，直接删，别留着烧钱" % len(drops))
        A("-" * 58)
        A(",".join(drops))
        A("")

    A("=" * 58)
    A("[全部关键词 · 词+价  (Tab 分隔，粘进 Excel 自动分两列)]")
    A("=" * 58)
    for lay in kw["layers"]:
        for it in lay["items"]:
            A("%s\t%.1f" % (it["word"], it["bid"]))
    for w in adds:
        bid = kw["layers"][2]["items"][0]["bid"] if kw["layers"][2]["items"] else 5.0
        A("%s\t%.1f" % (w, bid))
    A("")
    A("=" * 58)
    A("[全部关键词 · 词,价  (逗号分隔；批量改价框也认逗号时用这段)]")
    A("=" * 58)
    for lay in kw["layers"]:
        for it in lay["items"]:
            A("%s,%.1f" % (it["word"], it["bid"]))
    for w in adds:
        bid = kw["layers"][2]["items"][0]["bid"] if kw["layers"][2]["items"] else 5.0
        A("%s,%.1f" % (w, bid))
    A("")
    A("共 %d 个在投词（不含删除清单里的 %d 个）" % (total + len(adds), len(drops)))
    return "\n".join(L) + "\n"


def creative_titles(store, prof, goal):
    """三套标题：数字型、痛点型、身份型。小红书/点评的点击逻辑不同，
    分场景测试比一套用到底强。"""
    name = re.sub(r"[（(].*?[）)]", "", store.get("store", "")).strip()
    price = store.get("avg_price")
    feat = []
    if store.get("seats"):
        feat.append("%s 个位子" % store["seats"])
    if store.get("rooms"):
        feat.append("%s 个包厢" % store["rooms"])
    main = store.get("signature") or (prof["keywords"][0] if prof["keywords"] else "招牌菜")

    t1 = ("%s｜人均%d %s" % (name, int(price), main)
          if price else "%s｜%s" % (name, main))
    t2 = ("能坐%s人的%s，%s" % (store.get("seats"), name, main)
          if store.get("seats") else "藏在%s的%s，%s" %
          (store.get("district", "这里"), name, main))
    t3 = "%s宴请首选｜%s" % (main, name) if goal == "宴请" else "%s｜%s 本地人推荐" % (name, main)
    return [t1, t2, t3]


def selling_points(store, prof):
    pts = []
    if store.get("rooms"):
        pts.append("**%s 个独立包厢**——这是宴请场景最硬的差异化，"
                   "必须放进主图和标题" % store["rooms"])
    if store.get("signature"):
        pts.append("**%s** 作为主推品，单独拍一张特写做首图" % store["signature"])
    if store.get("fresh"):
        pts.append("**现点现做**——决策期长、愿意等，是加分项不是减分项，"
                   "在文案里主动说出来")
    pts.append("**人均 %s** 明示，不要藏着，藏价格反而降低点击"
               % (_price(store) if store.get("avg_price") else "中档"))
    pts.append("**真实环境图**（门头 + 大堂 + 包厢各一张），"
               "这是进店转化的最大变量")
    return pts


# ---------------------------------------------------------------- 入口

def main():
    ap = argparse.ArgumentParser(description="生成推广通投放方案")
    ap.add_argument("--profile", help="门店画像 JSON")
    ap.add_argument("--store", help="店名")
    ap.add_argument("--category", default="正餐")
    ap.add_argument("--city", default="")
    ap.add_argument("--district", default="", help="商圈/街道")
    ap.add_argument("--landmarks", default="", help="周边地标，逗号分隔")
    ap.add_argument("--avg-price", type=float, default=0, dest="avg_price")
    ap.add_argument("--price-range", default="", dest="price_range",
                    help="人均区间，如 100-150；给了就按中值测算，表里显示区间")
    ap.add_argument("--market-cpc", type=float, default=0, dest="market_cpc",
                    help="后台「高于50%%同行」的出价，用于校准五层出价（强烈建议填）")
    ap.add_argument("--add-keywords", default="", dest="add_keywords",
                    help="额外要加的节令/长尾词，逗号分隔")
    ap.add_argument("--drop-keywords", default="", dest="drop_keywords",
                    help="要删的过期或无效词，逗号分隔")
    ap.add_argument("--seats", type=int, default=0)
    ap.add_argument("--rooms", type=int, default=0, help="包厢数")
    ap.add_argument("--score", type=float, default=0)
    ap.add_argument("--reviews", type=int, default=0)
    ap.add_argument("--photos", type=int, default=0)
    ap.add_argument("--goal", default="拉新", choices=list(GOAL_BIAS.keys()))
    ap.add_argument("--budget", type=float, default=200, help="日预算（元）")
    ap.add_argument("--signature", default="", help="主推菜品")
    ap.add_argument("--out", default="./output")
    ap.add_argument("--budget-only", action="store_true", help="只算预算")
    args = ap.parse_args()

    if args.profile:
        with open(args.profile, encoding="utf-8") as f:
            store = json.load(f)
    else:
        store = {}
    for k in ("store", "category", "city", "district", "goal", "signature"):
        v = getattr(args, k, None)
        if v:
            store[k] = v
    for k in ("avg_price", "seats", "rooms", "score", "reviews", "photos"):
        v = getattr(args, k, 0)
        if v:
            store[k] = v
    # 人均区间（如 100-150）：按中值测算，表里显示区间。
    # 老板说"一百多"的时候，写成 125 是假精确；区间才是他心里的数，
    # 而且定向"中高消费"这个判断也需要看上限。
    if getattr(args, "market_cpc", 0):
        store["market_cpc"] = float(args.market_cpc)
    for k in ("add_keywords", "drop_keywords"):
        v = getattr(args, k, "")
        if v:
            store["extra_keywords" if k == "add_keywords" else "drop_keywords"] = v
    if getattr(args, "price_range", ""):
        nums = re.findall(r"\d+(?:\.\d+)?", args.price_range)
        if len(nums) >= 2:
            lo, hi = float(nums[0]), float(nums[1])
            store["price_range"] = "%g~%g" % (lo, hi)
            store["avg_price"] = round((lo + hi) / 2, 1)
        elif nums:
            store["avg_price"] = float(nums[0])
    if args.landmarks:
        store["landmarks"] = [x.strip() for x in re.split(r"[,，、]", args.landmarks) if x.strip()]

    if not store.get("store"):
        raise SystemExit("缺少店名：--store 或 --profile")

    goal = store.get("goal") or args.goal
    prof_name, prof = pick_profile(store.get("category", ""),
                                   " ".join(str(v) for v in store.values()))

    if args.budget_only:
        kwb = build_keywords(store, prof, goal, store.get("city", ""),
                             store.get("district", ""), store.get("landmarks"))
        m = calc_budget(store, prof, goal, args.budget, kwb["weighted_cpc"])
        banner("预算测算 | %s" % store["store"])
        print("假设 CPC %.2f 元 / 到店率 %.1f%% / 人均 %d 元"
              % (m["cpc_assumed"], m["cvr_assumed"] * 100, m["avg_price"]))
        for p in m["plans"]:
            print("  日预算 %4d 元 → 点击 %3d 次 → 到店 %4s 单 / %3d 人 → "
                  "营收 %6d 元 → ROI %.1f" %
                  (p["day_budget"], p["clicks"], p["orders"], p["guests"],
                   p["revenue"], p["roi"]))
        return

    kw = build_keywords(store, prof, goal, store.get("city", ""),
                        store.get("district", ""), store.get("landmarks"))
    hours = hour_weights(prof, goal, store)
    wfactor = weekday_factor(goal, prof)
    money = calc_budget(store, prof, goal, args.budget, kw["weighted_cpc"])
    health = health_check(store)

    d = store_dir(args.out, store["store"])
    ensure_dir(d)
    md = render(store, prof_name, prof, goal, kw, hours, wfactor, money,
                health, os.path.join(d, "ads_plan.json"))

    md_path = os.path.join(d, "ads_plan.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md)

    cp_path = os.path.join(d, "keywords_copy.txt")
    with open(cp_path, "w", encoding="utf-8") as f:
        f.write(render_copy(store, kw, money))

    write_json(os.path.join(d, "ads_plan.json"), {
        "store": store,
        "profile": prof_name,
        "goal": goal,
        "budget": args.budget,
        "keywords": kw,
        "hour_weights": hours,
        "weekday_factor": wfactor,
        "budget_estimate": money,
        "health": {"blocked": health["blocked"]},
    })

    banner("推广通方案 | %s" % store["store"])
    print("品类画像   %s" % prof["label"])
    print("投放目标   %s（%s）" % (goal, GOAL_BIAS[goal]["note"]))
    print("关键词     %d 个，分 5 层，基准 CPC %.1f 元" %
          (sum(len(l["items"]) for l in kw["layers"]), kw["base_cpc"]))
    print("主力时段   %02d-%02d 与 %02d-%02d，饭点前 %s 小时起量" %
          (prof["lunch"][0], prof["lunch"][1], prof["dinner"][0],
           prof["dinner"][1], prof["lead_hours"]))
    p = money["plans"][1]
    print("预算测算   日 %d 元 → 约 %d 次点击 → %s 单 / %d 人 → ROI %.1f" %
          (p["day_budget"], p["clicks"], p["orders"], p["guests"], p["roi"]))
    if health["blocked"]:
        print("体检提示   %s 未通过，建议先补再投" % "、".join(health["blocked"]))
    else:
        print("体检       全部通过")
    print("\n方案文件   %s" % md_path)
    print("配置文件   %s" % os.path.join(d, "ads_plan.json"))
    print("复制版     %s" % cp_path)


if __name__ == "__main__":
    main()
