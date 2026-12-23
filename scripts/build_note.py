#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""出图：把选好的图拼成一套小红书成品（封面 + 单图 + 拼图）。

与常见实现的差别：
  * 不用人工指定"第几张图放哪个位置"——按分数自动分配角色，一条命令出整套
  * 单图用"完整呈现 + 同图模糊补底"，不裁掉主体（裁切是小店图最常见的翻车点）
  * 拼图加白缝，成品更像杂志内页，不是生硬贴图
  * 硬约束：一张源图在整套成品里只用一次，违反直接报错

尺寸固定 1080x1440（3:4），这是小红书画集的原生比例。

用法：
  python build_note.py --dir ./output/2026-12-23/某店 --title "港式复古火锅|一楼一饭店"
  python build_note.py --dir ... --title "..." --sub "北京中关村" --tag "火锅 · 人均120"
"""

from common import *  # noqa: F401,F403

import argparse
import datetime
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps  # noqa: E402


def open_img(path):
    """打开图片并应用 EXIF 方向标记。

    手机直出的照片普遍带 Orientation 标记，PIL 默认不处理，像素仍是"躺着的"。
    实测一张竖着拍的清蒸鱼（像素 4032x3024 横图）被当成横图处理后，
    成品里鱼变成侧躺、上下留出大片模糊边。实拍图必须走这里。
    """
    im = Image.open(path)
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:
        pass
    return im

ensure_runtime(["PIL"])

W, H = 1080, 1440
GAP = 10          # 拼图白缝
OUTPUT_SUB = "成品"


def load_font(size, bold=True):
    p = find_font(bold=bold)
    if p:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            pass
    return ImageFont.load_default()


def crop_fill(im, w, h):
    """等比裁切填满，用于拼图每格。"""
    im = im.convert("RGB")
    tr, sr = w / float(h), im.width / float(im.height)
    if sr > tr:
        nw = int(im.height * tr)
        left = (im.width - nw) // 2
        im = im.crop((left, 0, left + nw, im.height))
    else:
        nh = int(im.width / tr)
        top = (im.height - nh) // 2
        im = im.crop((0, top, im.width, top + nh))
    return im.resize((w, h), Image.Resampling.LANCZOS)


def fit_full(im, w=W, h=H, tint=(28, 22, 18), blur=42, mix=0.42):
    """完整呈现：不裁主体，留白处用同图高斯模糊 + 压暗补底。"""
    im = im.convert("RGB")
    bg = im.resize((w, h), Image.Resampling.LANCZOS).filter(
        ImageFilter.GaussianBlur(blur))
    bg = Image.blend(bg, Image.new("RGB", (w, h), tint), mix)
    s = min(w / float(im.width), h / float(im.height))
    nw, nh = max(1, int(im.width * s)), max(1, int(im.height * s))
    bg.paste(im.resize((nw, nh), Image.Resampling.LANCZOS),
             ((w - nw) // 2, (h - nh) // 2))
    return bg


def cover_base(im):
    """封面底图：横图完整呈现，竖图裁切铺满。

    横图硬裁成 3:4 会切掉左右大半（4:3 的图只留中间 56% 宽），
    菜品特写往往把"这是盘什么菜"裁没了，只剩局部虚化细节，主体反而不明。
    所以横图改为完整呈现 + 模糊补底；竖图裁切只切上下，主体保得住，
    铺满的视觉冲击也更强。
    """
    im = im.convert("RGB")
    ratio = im.width / float(im.height)
    target = W / float(H)
    dev = abs(ratio - target) / target
    if dev <= 0.08:
        return fit_full(im)
    if ratio > 1.15:  # 横图：不裁主体，宁可留模糊底
        # 先左右各收一点再补底，模糊边窄一些，"贴图感"轻很多
        keep = int(im.width * 0.86)
        x0 = (im.width - keep) // 2
        return fit_full(im.crop((x0, 0, x0 + keep, im.height)), blur=34, mix=0.58)
    return crop_fill(im, W, H)


def wrap_text(text, font, max_w, draw):
    """按像素宽度折行（中文逐字，英文按词）。"""
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        trial = cur + ch
        if draw.textlength(trial, font=font) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def draw_tag(img, text, xy=(48, 48)):
    """左上角品类标签：圆角色块 + 文字。"""
    if not text:
        return img
    d = ImageDraw.Draw(img)
    f = load_font(34, bold=True)
    pad_x, pad_y = 24, 12
    tw = d.textlength(text, font=f)
    x, y = xy
    box = [x, y, x + tw + pad_x * 2, y + 34 + pad_y * 2]
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=14, fill=(196, 30, 42, 235))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    ImageDraw.Draw(img).text((x + pad_x, y + pad_y - 2), text, font=f, fill=(255, 255, 255))
    return img


def base_of(im, mode="auto"):
    """按指定方式铺底：auto 自动判断 / full 完整呈现 / fill 裁切铺满。

    实测两类图要区别对待：
      菜品特写是横构图但主体细碎，硬裁只留中间 56% 宽，整盘菜被切碎；
      门头照、圆桌全景、气球墙的主体本来就在画面中央，裁掉两侧反而更满。
    自动判断只能看比例，区分不了这两种情况，所以要留人工开关。
    """
    if mode == "fill":
        return crop_fill(im.convert("RGB"), W, H)
    if mode == "full":
        return fit_full(im.convert("RGB"))
    return cover_base(im)


def make_cover(src, title_lines, sub="", tag="", out=None, fit="auto"):
    """封面：大图 + 底部渐变 + 主标题描边 + 副标题 + 品类标签。"""
    base = base_of(open_img(src), fit)

    # 底部渐变。幂次 0.85（接近线性）保证标题压在亮色桌布/菜品上也能读清，
    # 太软的渐变在俯拍亮图上是白字灾难。
    grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    top = int(H * 0.42)
    for y in range(top, H):
        a = int(252 * ((y - top) / float(H - top)) ** 0.85)
        gd.line([(0, y), (W, y)], fill=(10, 8, 6, a))
    base = Image.alpha_composite(base.convert("RGBA"), grad).convert("RGB")

    base = draw_tag(base, tag, (48, 46))
    d = ImageDraw.Draw(base)

    f_sub = load_font(40, bold=False)
    f_big = load_font(92, bold=True)

    # 标题块整体贴底对齐（底边固定在 0.90H），但不下探进图片上半区
    line_h = 112
    block_h = (62 if sub else 0) + len(title_lines) * line_h
    y = max(int(H * 0.44), int(H * 0.90) - block_h)

    if sub:
        d.text((56, y), sub, font=f_sub, fill=(255, 226, 180),
               stroke_width=2, stroke_fill=(16, 11, 8))
        y += 62

    for ln in title_lines:
        d.text((54, y), ln, font=f_big, fill=(255, 255, 255),
               stroke_width=6, stroke_fill=(18, 12, 8))
        y += line_h

    if out:
        base.save(out, "JPEG", quality=94, subsampling=1)
    return base


def collage(paths, layout, out=None):
    """拼图：白缝分隔。layout ∈ grid4 / t1b2 / t2b1 / tb2 / col3"""
    canvas = Image.new("RGB", (W, H), (255, 255, 255))
    ims = [open_img(p).convert("RGB") for p in paths]
    g = GAP

    if layout == "grid4" and len(ims) >= 4:
        cw = (W - g * 3) // 2
        ch = (H - g * 3) // 2
        pos = [(g, g), (g * 2 + cw, g), (g, g * 2 + ch), (g * 2 + cw, g * 2 + ch)]
        for im, (x, y) in zip(ims[:4], pos):
            canvas.paste(crop_fill(im, cw, ch), (x, y))

    elif layout == "t1b2" and len(ims) >= 3:
        th = (H - g * 3) // 2
        cw = (W - g * 3) // 2
        bh = H - th - g * 3
        canvas.paste(crop_fill(ims[0], W - g * 2, th), (g, g))
        canvas.paste(crop_fill(ims[1], cw, bh), (g, th + g * 2))
        canvas.paste(crop_fill(ims[2], cw, bh), (g * 2 + cw, th + g * 2))

    elif layout == "t2b1" and len(ims) >= 3:
        th = (H - g * 3) // 2
        cw = (W - g * 3) // 2
        bh = H - th - g * 3
        canvas.paste(crop_fill(ims[0], cw, th), (g, g))
        canvas.paste(crop_fill(ims[1], cw, th), (g * 2 + cw, g))
        canvas.paste(crop_fill(ims[2], W - g * 2, bh), (g, th + g * 2))

    elif layout == "tb2" and len(ims) >= 2:
        th = (H - g * 3) // 2
        bh = H - th - g * 3
        canvas.paste(crop_fill(ims[0], W - g * 2, th), (g, g))
        canvas.paste(crop_fill(ims[1], W - g * 2, bh), (g, th + g * 2))

    elif layout == "col3" and len(ims) >= 3:
        ch = (H - g * 4) // 3
        for i, im in enumerate(ims[:3]):
            canvas.paste(crop_fill(im, W - g * 2, ch), (g, g + i * (ch + g)))

    else:
        canvas.paste(crop_fill(ims[0], W - g * 2, H - g * 2), (g, g))

    if out:
        canvas.save(out, "JPEG", quality=93, subsampling=1)
    return canvas


LAYOUT_COST = {"grid4": 4, "t1b2": 3, "t2b1": 3, "tb2": 2, "col3": 3}


def plan_roles(picked, target=8):
    """按分数自动分配角色：封面 1 + 单图若干 + 拼图若干（布局轮换，避免全是四宫格）。

    配比思路（对齐小红书画集习惯）：
      单图负责"空间大景"，拼图负责"菜品/细节密度"。
      单图占比约 30%，且至少 1 张、最多 3 张，其余用拼图填。
    """
    n = len(picked)
    if n < 3:
        return None

    cover = picked[0]
    rest = picked[1:]

    target = max(3, min(target, 9))
    remaining = target - 1

    if remaining >= 2:
        n_single = max(1, min(3, int(round(remaining * 0.3))))
    else:
        n_single = 0

    singles = [r["path"] for r in rest[:n_single]]
    pool = rest[n_single:]

    n_collage = remaining - n_single
    layouts = ["grid4", "t1b2", "tb2", "t2b1", "grid4", "col3"]

    collages, i = [], 0
    for k in range(n_collage):
        if i >= len(pool):
            break
        left = len(pool) - i
        lay = None
        for cand in layouts[k % len(layouts):] + layouts[:k % len(layouts)]:
            if left >= LAYOUT_COST[cand]:
                lay = cand
                break
        if not lay:
            break
        cost = LAYOUT_COST[lay]
        collages.append((lay, [r["path"] for r in pool[i:i + cost]]))
        i += cost

    return {
        "cover": cover["path"],
        "singles": singles,
        "collages": collages,
        "used": [cover["file"]]
                + [os.path.basename(p) for p in singles]
                + [os.path.basename(p) for _, ps in collages for p in ps],
    }


def plan_from_file(pl, picked):
    """按人工指定方案出图，编号对应 selected.json 里 picked 的顺序（从 1 开始）。

    为什么需要它：自动分配只保证"分数高"，保证不了"主题一致"。
    实测中很容易把中式宫廷风、绿色工业风、烧鹅三张不同店的图拼进同一张，
    成品一眼就假。复核时按 环境/菜品/门头 分组后再出图，质感差很多。
    """
    def g(i):
        return picked[int(i) - 1]

    cover = g(pl["cover"])
    singles = [g(i) for i in pl.get("singles", [])]
    collages = []
    for item in pl.get("collages", []):
        if isinstance(item, dict):
            lay, nums = item.get("layout", "grid4"), item.get("images", [])
        else:
            lay, nums = item[0], item[1]
        if len(nums) < 2:
            continue
        collages.append((lay, [g(i)["path"] for i in nums]))

    return {
        "cover": cover["path"],
        "singles": [s["path"] for s in singles],
        "collages": collages,
        "used": [cover["file"]] + [s["file"] for s in singles]
                + [os.path.basename(p) for _, ps in collages for p in ps],
    }


def main():
    ap = argparse.ArgumentParser(description="生成封面 / 单图 / 拼图成品")
    ap.add_argument("--dir", required=True, help="店铺目录")
    ap.add_argument("--title", default="", help="封面主标题，多行用 | 分隔")
    ap.add_argument("--sub", default="", help="封面副标题（城市/商圈/人均）")
    ap.add_argument("--tag", default="", help="左上角标签（品类）")
    ap.add_argument("--count", type=int, default=8, help="成品目标张数（3~9）")
    ap.add_argument("--plan", default="",
                    help="精确排版方案 JSON（复核后按主题分组用），格式见 SKILL.md")
    ap.add_argument("--no-clean", action="store_true", help="保留上次成品")
    ap.add_argument("--cover-fit", choices=["auto", "full", "fill"], default="auto",
                    help="封面铺底：auto 自动 / full 完整呈现 / fill 裁切铺满")
    ap.add_argument("--single-fit", choices=["auto", "full", "fill"], default="auto",
                    help="单图铺底：门头、圆桌、气球墙这类横构图选 fill 更满")
    args = ap.parse_args()

    d = os.path.abspath(args.dir)
    sel = read_json(os.path.join(d, "selected.json"))
    if not sel or not sel.get("picked"):
        print("[错误] 没有 selected.json，请先跑 pick_images.py")
        return 1

    picked = sel["picked"]
    if len(picked) < 3:
        print("[错误] 可用图只有 %d 张，至少需要 3 张" % len(picked))
        return 2

    outdir = ensure_dir(os.path.join(d, OUTPUT_SUB))
    if not args.no_clean:
        olds = [f for f in os.listdir(outdir) if f.lower().endswith(".jpg")]
        # 成品一般不超过 9 张；数量异常说明目录被动过，不动它更安全
        if len(olds) <= 30:
            for fn in olds:
                try:
                    os.remove(os.path.join(outdir, fn))
                except Exception:
                    pass

    if args.plan:
        pl = read_json(args.plan)
        if not pl:
            print("[错误] 读不到方案文件：%s" % args.plan)
            return 1
        try:
            plan = plan_from_file(pl, picked)
        except Exception as e:
            print("[错误] 方案文件有误（检查编号是否超出 1~%d）：%s" % (len(picked), e))
            return 1
        print("[方案] 使用手工指定排版")
    else:
        plan = plan_roles(picked, args.count)
    if not plan:
        print("[错误] 无法规划排版")
        return 2

    # 标题
    if args.title:
        title_lines = [t.strip() for t in args.title.split("|") if t.strip()]
    else:
        title_lines = [sel.get("store") or "探店"]

    banner("出图 | %s" % (sel.get("store") or os.path.basename(d)))

    files = []
    cover_path = os.path.join(outdir, "01_封面.jpg")
    make_cover(plan["cover"], title_lines, args.sub, args.tag, cover_path,
               args.cover_fit)
    files.append(cover_path)
    print("[封面] 01_封面.jpg  「%s」" % " / ".join(title_lines))

    idx = 2
    for p in plan["singles"]:
        out = os.path.join(outdir, "%02d_单图.jpg" % idx)
        base_of(open_img(p), args.single_fit).save(out, "JPEG", quality=93, subsampling=1)
        files.append(out)
        print("[单图] %02d_单图.jpg   ← %s" % (idx, os.path.basename(p)))
        idx += 1

    for lay, ps in plan["collages"]:
        out = os.path.join(outdir, "%02d_拼图_%s.jpg" % (idx, lay))
        collage(ps, lay, out)
        files.append(out)
        print("[拼图] %02d_拼图_%s.jpg   ← %s" % (idx, lay, ", ".join(os.path.basename(x) for x in ps)))
        idx += 1

    # 零复用校验
    used = plan["used"]
    dup = [x for x in set(used) if used.count(x) > 1]
    assert not dup, "源图被重复使用: %s" % dup

    write_json(os.path.join(d, "manifest.json"), {
        "store": sel.get("store"),
        "built_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "size": "%dx%d" % (W, H),
        "outputs": [os.path.basename(f) for f in files],
        "sources_used": used,
        "unused": [p["file"] for p in picked if p["file"] not in used],
    })

    print("\n[成品 %d 张] %s" % (len(files), outdir))
    print("[清单] manifest.json 已记录源图对应关系（零复用已校验通过）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
