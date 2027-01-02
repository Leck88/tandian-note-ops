#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""plan_moments.py —— 商家朋友圈营销文档生成器

探店笔记是"公域种草"，朋友圈是"私域成交"。商家天天发圈，但多数人
只在节日当天临时想一句"今天冬至，来吃饺子"，既没提前量，也没节奏。

这个脚本做的事：把"一年 12 个月的营销日历"和"某个节点 3~5 套朋友圈
文案"一次给全——每套带**定时发布时刻**、**文案**、**文生图关键词**
（中英双语，直接喂给即梦/文心一格/Flux/Midjourney）。

用法：
  # 单个节点（最常用）
  python plan_moments.py --store "e格私厨" --category 客家菜 \
      --city 深圳 --district 西丽 --price-range "100-150" --rooms 11 \
      --signature "招牌草鹅,脆皮牛腩,清润老鸽汤" \
      --node 元旦 --count 5 --out ./output/moments

  # 整月
  python plan_moments.py --store "e格私厨" --month 1 --out ./output/moments

  # 全年日历（不展开文案）
  python plan_moments.py --store "e格私厨" --year 2027

输出（都写在 --out 目录下）：
  moments_plan.md     给老板看的完整文档（日历 + 逐套文案 + 配图 prompt）
  moments_plan.json   结构化数据（给程序读）
  moments_copy.txt    一键复制版：按发布时间排序，直接贴微信
  prompts.txt         文生图关键词：中文一行、英文一行，按套分组
"""
import argparse
import datetime
import os
import sys

from common import banner, ensure_dir, write_json          # noqa: E402
import lunar_calendar as LC                                # noqa: E402

WEEK_CN = "一二三四五六日"


# ---------------------------------------------------------------- 文案大类

# 每个大类 5 套：预热 / 当天上午 / 午市 / 晚市 / 返场
# 占位符：
#   {store} {city} {district} {price} {phone} {rooms} {party}
#   {node} {d} {dish} {hook}
TEMPLATES = {
    "party": {
        "warmup": (
            "{d}天后就是{node}。\n"
            "{store}的{node}位子，今天开始订——\n"
            "{rooms}间包厢，订完就加不了了。\n"
            "不是端着，是灶就这么多，菜得现做。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_am": (
            "{node}，{store}照常开门。\n"
            "早上刚到的货，师傅已经在备菜了。\n"
            "{hook}\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_lunch": (
            "【{node}·今日主打】\n"
            "{dish}\n"
            "{price}\n"
            "不是节日限定，是平时就这么做。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_dinner": (
            "{node}的晚市，是今天最满的一轮。\n"
            "{rooms}间包厢，晚市一般会坐满。\n"
            "带朋友、带家人、带同事，都合适。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "next_day": (
            "{node}这一天，谢谢每一个来的人。\n"
            "今天照常营业，位子比昨天好订。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
    },
    "couple": {
        "warmup": (
            "{d}天后是{node}。\n"
            "两个人的饭，最难订。\n"
            "{store}留了靠窗的位子，提前说一声就行。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_am": (
            "{node}快乐。\n"
            "今天的桌子，我们摆得比平时讲究一点。\n"
            "两个人，慢慢吃。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_lunch": (
            "{node}的菜单，我挑了三道：\n"
            "{dish}\n"
            "没有花里胡哨的摆盘，就是好吃。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_dinner": (
            "{node}的晚市，{store}只留了靠窗的位子。\n"
            "两个人的饭，不用太吵。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "next_day": (
            "{node}过完了。\n"
            "昨天来吃饭的那对，走的时候说了句「明年还来」。\n"
            "这句话，比什么都值。\n"
            "📍{city}·{district}"
        ),
    },
    "family": {
        "warmup": (
            "{d}天后是{node}。\n"
            "{hook}\n"
            "{store}的包厢能坐下{party}个人，提前订。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_am": (
            "{node}，带家里人来吃顿饭。\n"
            "老人小孩都能吃的菜，我们有。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_lunch": (
            "{node}这天，点这几道就够了：\n"
            "{dish}\n"
            "不辣、不油，老人小孩都能吃。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_dinner": (
            "{node}的包厢，今天还剩几间。\n"
            "一家人坐一桌，比什么都强。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "next_day": (
            "{node}这一天，店里最热闹的是那几桌一家人。\n"
            "老人笑，小孩闹，中间那盘菜转了一圈又一圈。\n"
            "明天照常营业。\n"
            "📍{city}·{district}"
        ),
    },
    "reunion": {
        "warmup": (
            "{d}天后是{node}。\n"
            "{node}的桌，{store}今天开始订。\n"
            "{rooms}间包厢，订完为止。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_am": (
            "{node}。\n"
            "{store}今天照常营业，包厢还有位子。\n"
            "一家人的饭，我们准备好了。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_lunch": (
            "{node}的桌上，少不了这几道：\n"
            "{dish}\n"
            "{price}\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_dinner": (
            "{node}的晚市，是一年里最热闹的一晚。\n"
            "{rooms}间包厢，今晚全开。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "next_day": (
            "{node}过完了。\n"
            "店里收拾干净，明天照常开门。\n"
            "谢谢每一个来吃饭的人。\n"
            "📍{city}·{district}"
        ),
    },
    "season": {
        "warmup": (
            "{d}天后是{node}。\n"
            "{hook}\n"
            "{store}备了应季的菜，一年就这一次。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_am": (
            "{node}。\n"
            "{hook}\n"
            "今天来，吃应季的。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_lunch": (
            "{node}吃什么？\n"
            "{dish}\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "day_dinner": (
            "{node}的晚上，天凉了，来碗热的。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        # 夏至/立秋还在热天，说"天凉了"不对，单独一版
        "day_dinner_hot": (
            "{node}的晚上，天还热着，吃点清爽的。\n"
            "📍{city}·{district}｜📞{phone}"
        ),
        "next_day": (
            "{node}过了。\n"
            "下一个节气，{store}还在。\n"
            "📍{city}·{district}"
        ),
    },
}

# 节点专属一句话（插在"当天上午"那套里，避免所有节日文案长得一样）
NODE_HOOKS = {
    "元旦": "新的一年，第一顿饭吃好点。",
    "小年": "小年一过，年就正式开始了。",
    "妇女节": "今天，她说了算。",
    "跨年": "倒数之前，先把肚子填饱。",
    "圣诞": "圣诞不一定要吃西餐。",
    "国庆": "七天假，总得有一顿是坐下来好好吃的。",
    "劳动节": "放假了，先吃顿好的。",
    "春节": "一年到头，就这顿饭最重要。",
    "除夕": "年夜饭，是一年里最不能将就的一顿。",
    "中秋": "月亮圆，人也该齐。",
    "端午": "端午安康。",
    "元宵": "元宵过完，年才算过完。",
    "七夕": "今天适合吃点好的。",
    "情人节": "今天适合吃点好的。",
    "母亲节": "今天，陪妈妈吃顿饭。",
    "父亲节": "今天，陪爸爸喝一杯。",
    "儿童节": "今天，孩子说了算。",
    "教师节": "谢谢老师。",
    "重阳": "重阳敬老，带长辈吃顿饭。",
    "冬至": "冬至大过年。",
    "立春": "春天来了，吃点应季的。",
    "清明": "清明，青团季。",
    "夏至": "夏至面，吃了夏天就来了。",
    "立秋": "贴秋膘的时候到了。",
    "霜降": "霜降吃柿子。",
    "小寒": "小寒进补，来碗热的。",
    "腊八": "过了腊八就是年。",
    "尾牙": "年底了，公司的尾牙该安排了。",
    "散伙饭": "散伙饭，得吃顿好的。",
    "升学宴": "金榜题名，摆一桌。",
    "开学": "开学第一顿，吃点好的。",
    "暑期": "放暑假了，带娃来吃饭。",
    "双11": "双11 不光网上打折，店里也有。",
    "龙抬头": "二月二，吃猪头。",
}

# 还在热天的节气（说"天凉了"会错）
HOT_NODES = {"夏至", "立秋"}

# 5 套的发布节奏：(key, 相对节点天数, 时刻, 排期理由)
SLOTS = [
    ("warmup",    -3, "20:00", "晚饭后刷手机，预订决策的高峰"),
    ("day_am",     0, "09:30", "早上刚醒，决定今天去哪吃"),
    ("day_lunch",  0, "11:30", "饭点前，看完就想出门"),
    ("day_dinner", 0, "17:30", "下班前，决定晚上吃什么"),
    ("next_day",   1, "10:00", "假期第二天，捡漏心态最强"),
]

# 3 套 / 4 套时保留哪些槽位
COUNT_SLOTS = {
    3: ["warmup", "day_lunch", "next_day"],
    4: ["warmup", "day_am", "day_lunch", "next_day"],
    5: ["warmup", "day_am", "day_lunch", "day_dinner", "next_day"],
}


# ---------------------------------------------------------------- 文生图 prompt

# 按"套"给画面方向：预热=门头/包厢，上午=备菜/热气，午市=主菜特写，
# 晚市=包厢圆桌，返场=上菜/满座。
PROMPT_SCENE = {
    "warmup": {
        "zh": "中式餐厅门头夜景，暖黄灯光，玻璃门内隐约可见用餐客人，红灯笼，无文字，手机美食摄影，浅景深",
        "en": "Chinese restaurant storefront at night, warm yellow lighting, diners blurred behind glass door, red lantern, no text, smartphone food photography, shallow depth of field",
        "dish": False,
    },
    "day_am": {
        "zh": "餐厅后厨备菜场景，师傅在切配，热气升腾，暖光，自然光，纪实摄影",
        "en": "restaurant kitchen prep scene, chef slicing ingredients, steam rising, warm light, natural light, documentary photography",
        "dish": False,
    },
    "day_lunch": {
        "zh": "菜品特写，俯拍 45 度，热气腾腾，酱汁油亮，深色木桌，暖黄侧光，手机美食摄影，浅景深",
        "en": "close-up of a Chinese dish, 45-degree overhead, steaming, glossy sauce, dark wood table, warm side light, smartphone food photography, shallow depth of field",
        "dish": True,
    },
    "day_dinner": {
        "zh": "中式包厢圆桌全景，转盘上摆满菜，暖光吊灯，家庭聚餐氛围，广角，室内摄影",
        "en": "private dining room with round table, lazy susan full of dishes, warm pendant light, family dinner atmosphere, wide angle, interior photography",
        "dish": False,   # 圆桌全景里菜品是配景，单点一道菜反而挤
    },
    "next_day": {
        "zh": "服务员端菜上桌，桌面菜色丰富，客人举筷，暖色调，生活感，抓拍",
        "en": "waiter serving dishes to table, rich spread, guests with chopsticks, warm tone, candid lifestyle shot",
        "dish": True,
    },
}

# 常见菜的视觉描述（菜名直接喂给文生图模型经常画不对，补一句画面描述更稳）
# 值是 (中文, English) —— 英文 prompt 里不能混中文，模型会看不懂
DISH_VISUAL = {
    "草鹅": ("整只卤鹅切盘，鹅皮琥珀色油亮，配一小碟蘸料",
             "sliced braised goose on a plate, glossy amber skin, small dipping sauce dish"),
    "脆皮牛腩": ("红烧牛腩块，酱汁浓稠发亮，砂锅盛装",
                 "braised beef brisket chunks in thick glossy sauce, clay pot"),
    "老鸽汤": ("清炖老鸽汤，汤色清亮，红枣枸杞",
               "clear simmered pigeon soup, red dates and goji berries, light broth"),
    "沙姜猪肚": ("凉拌猪肚丝，沙姜末，香菜点缀，白瓷盘",
                 "cold shredded pork stomach salad, sand ginger, cilantro, white porcelain plate"),
    "水煮活鱼": ("红油水煮鱼，辣椒花椒铺面，大盆盛装，热气",
                 "Sichuan boiled fish in red chili oil, chili and peppercorns, large basin, steaming"),
    "毛式红烧肉": ("红烧肉方块，酱红油亮，葱花点缀，白瓷盘",
                   "red-braised pork belly cubes, glossy dark red sauce, scallion garnish, white plate"),
    "永州血鸭": ("永州血鸭，鸭肉裹浓稠酱汁，青红椒",
                 "Hunan blood duck, duck pieces in thick dark sauce, green and red chilies"),
    "花螺焖鸡": ("花螺焖鸡，砂锅，螺肉和鸡块，酱汁浓稠",
                 "braised chicken with sea snails in clay pot, thick sauce"),
    "蒜蓉蒸鲍鱼": ("蒜蓉蒸鲍鱼，鲍鱼带壳，蒜蓉金黄，葱花",
                   "steamed abalone in shell with golden garlic, scallion"),
    "姜葱炒花甲": ("姜葱炒花甲，开口花甲，葱段姜片，锅气",
                   "stir-fried clams with ginger and scallion, wok hei"),
    "油麦菜": ("蒜蓉炒油麦菜，翠绿油亮，白瓷盘",
               "stir-fried Indian lettuce with garlic, bright green, white plate"),
    "腊肉炒饭": ("腊肉炒饭，米粒分明，腊肉丁，葱花，炒锅",
                 "cured pork fried rice, distinct grains, scallion, wok"),
}


def dish_visual(name):
    """菜名 -> (中文描述, 英文描述)。匹配不到就返回菜名本身。"""
    if not name:
        return "招牌菜", "signature dish"
    for k, (zh, en) in DISH_VISUAL.items():
        if k in name:
            return zh, en
    return name, name


def make_prompts(slot, dish, node):
    """返回 (中文 prompt, 英文 prompt)。"""
    scene = PROMPT_SCENE.get(slot, PROMPT_SCENE["day_lunch"])
    if scene["dish"]:
        dv_zh, dv_en = dish_visual(dish)
        zh = "%s，%s，节日氛围，暖色调，真实食物质感，3:4 竖图" % (scene["zh"], dv_zh)
        en = ("%s, %s, festive mood, warm tone, realistic food texture, "
              "3:4 vertical" % (scene["en"], dv_en))
    else:
        zh = "%s，节日氛围，暖色调，真实食物质感，3:4 竖图" % scene["zh"]
        en = ("%s, festive mood, warm tone, realistic food texture, "
              "3:4 vertical" % scene["en"])
    return zh, en


# ---------------------------------------------------------------- 渲染

def fmt_cn(d):
    return "%d月%d日（周%s）" % (d.month, d.day, WEEK_CN[d.weekday()])


def cn_weekday(d):
    return "周" + WEEK_CN[d.weekday()]


def build_vals(store, cat, city, district, price, rooms, phone, signature, node, hook):
    return {
        "store": store or "【待填：店名】",
        "city": city or "【待填：城市】",
        "district": district or "【待填：商圈】",
        "price": ("人均 %s" % price) if price else "【待填：人均】",
        "phone": phone or "【待填：电话】",
        "rooms": str(rooms) if rooms else "几",
        "party": "十来",
        "node": node,
        "dish": signature or "【待填：招牌菜】",
        "hook": hook or "",
    }


def render_one(node, slot_key, days_to_node, store_vals, count):
    """渲染一套文案，返回 dict。"""
    style = node["style"]
    tpl = TEMPLATES[style][slot_key]
    if style == "season" and slot_key == "day_dinner" and node["name"] in HOT_NODES:
        tpl = TEMPLATES[style]["day_dinner_hot"]
    vals = dict(store_vals)
    vals["node"] = node["name"]          # 整月模式时每个节点的名字不一样
    # 预热套里 {d} 是"还有几天"——用绝对值，-3 天就是"还有 3 天"
    vals["d"] = str(abs(days_to_node) or 1)

    # 菜品：多道时取前 2 道拼一行，避免文案太长
    dish_line = "、".join(vals["dish"].split(",")[:2]) if vals["dish"] else ""
    vals["dish"] = dish_line

    text = tpl.format(**vals)
    # 兜底：清掉没填的空行（比如 hook 为空时多出的空行）
    text = "\n".join([ln for ln in text.split("\n") if ln.strip() != ""])

    d = datetime.date.fromisoformat(node["date"])
    pub_date = d + datetime.timedelta(days=days_to_node)
    pub_time = dict((k, t) for k, _, t, _ in SLOTS)[slot_key]

    return {
        "slot": slot_key,
        "publish_date": pub_date.isoformat(),
        "publish_time": pub_time,
        "publish_at": "%s %s" % (fmt_cn(pub_date), pub_time),
        "text": text,
        "zh_prompt": make_prompts(slot_key, vals["dish"], node["name"])[0],
        "en_prompt": make_prompts(slot_key, vals["dish"], node["name"])[1],
    }


def render_node(node, store_vals, count, start_date):
    """生成一个节点的 N 套文案。

    注意：发布窗口已经过了的套（比如 12-31 才生成 1-1 元旦的"预热"）
    也照常生成，只打上 expired 标记。商家拿文案是为了"明天就发"，
    少一套不如多一套——标注清楚让用户自己决定用不用。
    """
    slots = COUNT_SLOTS.get(count, COUNT_SLOTS[5])
    hook = NODE_HOOKS.get(node["name"], "")
    d = datetime.date.fromisoformat(node["date"])
    out = []
    for k in slots:
        dt_days = dict((s, n) for s, n, _, _ in SLOTS)[k]
        vals = dict(store_vals)
        vals["hook"] = hook
        item = render_one(node, k, dt_days, vals, count)
        why = dict((s, w) for s, _, _, w in SLOTS)[k]
        if node["kind"] in ("term", "season") and k == "next_day":
            why = "节点刚过，顺势收个尾，别硬推"
        item["why"] = why
        item["expired"] = bool(start_date) and (d + datetime.timedelta(days=dt_days)) < start_date
        out.append(item)
    return out


# ---------------------------------------------------------------- 输出

def write_md(path, nodes, all_nodes, year, store, count, start_date, store_vals, today=None):
    today = today or start_date
    lines = []
    lines.append("# %s 朋友圈营销日历 · %d 年\n" % (store, year))
    lines.append("> 生成日期：%s ｜ 全年 %d 个节点 ｜ 本次展开 %d 个 ｜ 每节点 %d 套文案 ｜ 文生图 prompt 见 `prompts.txt`\n"
                 % (today.isoformat(), len(all_nodes), len(nodes), count))

    lines.append("\n## 一、全年节点总览\n")
    lines.append("| 月 | 节点 | 日期 | 级别 | 预热起 | 主题 |")
    lines.append("|---|---|---|---|---|---|")
    for n in all_nodes:
        d = datetime.date.fromisoformat(n["date"])
        pre = d - datetime.timedelta(days=n["preheat"])
        lines.append("| %d | %s | %s | %s | %s | %s |" % (
            d.month, n["name"], d.strftime("%m-%d ") + cn_weekday(d),
            {1: "★★★ 必打", 2: "★★ 常规", 3: "★ 可做"}[n["tier"]],
            pre.strftime("%m-%d"), n["theme"]))

    lines.append("\n## 二、逐节点文案\n")
    if not nodes:
        lines.append("\n> 本次只出日历（`--no-expand`），没有展开文案。"
                     "去掉 `--no-expand` 即可展开全部节点。\n")
    last_month = 0
    for n in nodes:
        d = datetime.date.fromisoformat(n["date"])
        if d.month != last_month:
            if last_month:
                lines.append("\n---\n")
            last_month = d.month
            lines.append("\n> **════ %d 月 ════**\n" % d.month)
        lines.append("\n### %s ｜ %s（%s）\n" % (n["name"], d.isoformat(), cn_weekday(d)))
        lines.append("**主题**：%s ｜ **建议预热**：提前 %d 天 ｜ **文案大类**：%s\n"
                     % (n["theme"], n["preheat"], n["style"]))

        sets = render_node(n, store_vals, count, start_date)
        for i, s in enumerate(sets, 1):
            flag = "  ⚠ 这个时间点已过，可当参考" if s.get("expired") else ""
            lines.append("\n#### %s · %s%s\n" % ("①②③④⑤"[i - 1], s["publish_at"], flag))
            lines.append("> %s\n" % s["why"])
            lines.append("**文案**：\n")
            lines.append("```")
            lines.append(s["text"])
            lines.append("```")
            lines.append("\n**配图 prompt**：\n")
            lines.append("- 中文：%s" % s["zh_prompt"])
            lines.append("- EN：%s\n" % s["en_prompt"])

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def write_copy_txt(path, nodes, store_vals, count, start_date):
    """一键复制版：按发布时间排序，一块一套，直接贴微信。"""
    rows = []
    for n in nodes:
        for s in render_node(n, store_vals, count, start_date):
            rows.append((s["publish_date"], s["publish_time"], n["name"], s))
    rows.sort(key=lambda x: (x[0], x[1]))

    lines = ["# %s 朋友圈文案 · 一键复制版" % store_vals["store"],
             "# 用法：复制「——」之间的内容，直接粘贴到微信朋友圈。",
             "# 配图文生图关键词见 prompts.txt\n"]
    for _, _, name, s in rows:
        lines.append("=" * 56)
        lines.append("%s ｜ %s ｜ %s" % (name, s["publish_at"], s["why"]))
        lines.append("=" * 56)
        lines.append(s["text"])
        lines.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def write_prompts_txt(path, nodes, store_vals, count, start_date):
    lines = ["# 文生图关键词（中文 / 英文各一行，直接喂给文生图模型）",
             "# 推荐画幅 3:4 竖图（1080×1440），与朋友圈竖图一致。\n"]
    for n in nodes:
        for i, s in enumerate(render_node(n, store_vals, count, start_date), 1):
            lines.append("[%s 第%d套 · %s]" % (n["name"], i, s["publish_at"]))
            lines.append("中文: %s" % s["zh_prompt"])
            lines.append("EN  : %s" % s["en_prompt"])
            lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser(description="生成商家朋友圈营销文档")
    ap.add_argument("--store", required=True, help="店名")
    ap.add_argument("--category", default="", help="品类（客家菜/湘菜/火锅…）")
    ap.add_argument("--city", default="", help="城市")
    ap.add_argument("--district", default="", help="商圈/街道")
    ap.add_argument("--price-range", default="", help="人均区间，如 100-150")
    ap.add_argument("--rooms", type=int, default=0, help="包厢数")
    ap.add_argument("--phone", default="", help="订座电话")
    ap.add_argument("--signature", default="", help="招牌菜，逗号分隔")
    ap.add_argument("--node", default="", help="只生成这个节点，如 元旦")
    ap.add_argument("--month", type=int, default=0, help="整月，如 1")
    ap.add_argument("--year", type=int, default=0,
                    help="全年模式（默认展开全部节点文案，可配 --no-expand 只出日历）")
    ap.add_argument("--no-expand", action="store_true",
                    help="全年模式只出日历，不展开逐节点文案")
    ap.add_argument("--count", type=int, default=5, choices=[3, 4, 5],
                    help="每个节点出几套（3/4/5，默认 5）")
    ap.add_argument("--date", default="", help="起始日期 YYYY-MM-DD，默认今天")
    ap.add_argument("--out", default="./output/moments", help="输出目录")
    args = ap.parse_args()

    start = (datetime.date.fromisoformat(args.date) if args.date
             else datetime.date.today())
    year = args.year or start.year

    # 不指定年份时，自动找"最近的下一次"：
    # 12-31 要元旦 → 2026 年的元旦已经过了，应该给 2027 年的
    if not args.year:
        if args.node:
            cur = [n for n in LC.build_calendar(year) if n["name"] == args.node]
            if not cur or cur[0]["date"] < start.isoformat():
                year += 1
        elif args.month and args.month < start.month:
            year += 1

    all_nodes = LC.build_calendar(year)
    if not all_nodes:
        print("没有找到 %d 年的节点。" % year)
        return 1

    # 选节点
    if args.node:
        picked = [n for n in all_nodes if n["name"] == args.node]
        if not picked:
            names = "、".join(n["name"] for n in all_nodes)
            print("没找到「%s」。%d 年的节点有：%s" % (args.node, year, names))
            return 1
    elif args.month:
        picked = [n for n in all_nodes if int(n["date"][5:7]) == args.month]
    else:
        # 全年模式：默认展开全部节点；--no-expand 时只出日历
        picked = [] if args.no_expand else all_nodes

    store_vals = build_vals(
        args.store, args.category, args.city, args.district,
        args.price_range, args.rooms, args.phone, args.signature,
        args.node or (picked[0]["name"] if picked else ""), "")

    out_dir = ensure_dir(args.out)
    banner("%s 朋友圈营销文档 · %d 年" % (args.store, year))
    print("节点 %d 个；本次展开 %d 个节点 × %d 套" % (len(all_nodes), len(picked), args.count))

    # 全年模式不按"今天"打过期标记——整年日历是拿来规划用的，不是今天就要发
    mark_start = None if (args.year and not args.no_expand) else start

    # 1. md
    md_path = os.path.join(out_dir, "moments_plan.md")
    write_md(md_path, picked, all_nodes, year, args.store,
             args.count, mark_start, store_vals, today=start)
    print("\n[1/4] %s" % md_path)

    # 2. json
    data = {
        "store": args.store, "category": args.category, "city": args.city,
        "district": args.district, "price_range": args.price_range,
        "rooms": args.rooms, "phone": args.phone, "signature": args.signature,
        "year": year, "generated": start.isoformat(),
        "nodes": [dict(n, sets=render_node(n, store_vals, args.count, mark_start))
                  for n in picked],
        "calendar": all_nodes,
    }
    jp = os.path.join(out_dir, "moments_plan.json")
    write_json(jp, data)
    print("[2/4] %s" % jp)

    # 3. 一键复制
    cp = os.path.join(out_dir, "moments_copy.txt")
    write_copy_txt(cp, picked, store_vals, args.count, mark_start)
    print("[3/4] %s" % cp)

    # 4. 文生图 prompt
    pp = os.path.join(out_dir, "prompts.txt")
    write_prompts_txt(pp, picked, store_vals, args.count, mark_start)
    print("[4/4] %s" % pp)

    print("\n完成。先用记事本打开 moments_copy.txt 直接复制文案。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
