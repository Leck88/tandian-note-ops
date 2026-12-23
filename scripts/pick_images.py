#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选图：给 raw/ 里的候选图打分、去重、剔废，输出排序后的可用图池。

评分四维（百分制加权）：
  分辨率 40  —— 够 1080x1440 才撑得起小红书画质
  清晰度 30  —— 相邻像素梯度均值，糊图/截图一眼露馅
  构图比 20  —— 3:4 附近最贴合；极端长条（菜单截图、全景）重罚
  体积  10  —— 同尺寸下文件越大细节越多（有上限，防止超大 TIFF）

去重：dHash 64bit + 汉明距离，阈值 8；同簇只留分最高的一张。

顺带生成 contact_sheet.jpg（带编号缩略图总览），方便人眼复核。

用法：
  python pick_images.py --dir ./output/2026-12-23/某店
  python pick_images.py --dir ... --min-score 55 --max 10
"""

from common import *  # noqa: F401,F403

import argparse
import re
import urllib.parse
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps  # noqa: E402

ensure_runtime(["PIL"])


def sharpness(im, size=160):
    """清晰度：灰度缩小后求相邻像素绝对差均值。越糊越低。"""
    g = im.convert("L").resize((size, size), Image.LANCZOS)
    px = list(g.getdata())
    s = 0
    for y in range(1, size):
        row = y * size
        prow = (y - 1) * size
        for x in range(1, size):
            v = px[row + x]
            s += abs(v - px[row + x - 1]) + abs(v - px[prow + x])
    return s / float(size * size)


def dhash(im, size=8):
    """64bit 差值哈希，用于近似重复检测。"""
    g = im.convert("L").resize((size + 1, size), Image.LANCZOS)
    px = list(g.getdata())
    bits = 0
    for y in range(size):
        for x in range(size):
            left = px[y * (size + 1) + x]
            right = px[y * (size + 1) + x + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return bits


def hamming(a, b):
    return bin(a ^ b).count("1")


def flat_ratio(im, size=64):
    """纯色/单调画面占比：截屏、白底商品图常见。"""
    g = im.convert("L").resize((size, size), Image.LANCZOS)
    px = list(g.getdata())
    mean = sum(px) / len(px)
    var = sum((p - mean) ** 2 for p in px) / len(px)
    return var ** 0.5  # 标准差，越小越"平"


def evaluate(path, min_w=640):
    """给单张图打分，返回 dict。"""
    try:
        with Image.open(path) as im0:
            # 手机直出照片带 Orientation 标记，不处理会宽高颠倒、构图评分失真
            im0 = ImageOps.exif_transpose(im0) or im0
            w, h = im0.size
            fmt = (im0.format or "").upper()
            im = im0.convert("RGB")
            sh = sharpness(im)
            dh = dhash(im)
            flat = flat_ratio(im)
    except Exception as e:
        return {"file": os.path.basename(path), "score": 0, "reason": "解码失败:%s" % type(e).__name__}

    ratio = w / float(h)
    px = w * h
    size_b = os.path.getsize(path)

    # 分辨率分：1080x1440 ≈ 155 万像素为满分线
    size_s = min(1.0, (px / 1_560_000.0) ** 0.5)

    # 清晰度分：实测区间 6~45，映射到 0~1
    sharp_s = max(0.0, min(1.0, (sh - 6.0) / 32.0))

    # 构图分：3:4 = 0.75 最佳
    target = 0.75
    dev = abs(ratio - target) / target
    if ratio > 2.4 or ratio < 0.45:
        ratio_s = 0.15          # 长条全景、竖长截图
    else:
        ratio_s = max(0.0, 1.0 - dev * 0.9)

    # 体积分
    vol_s = min(1.0, (size_b / (900 * 1024.0)) ** 0.5)

    score = 100 * (0.40 * size_s + 0.30 * sharp_s + 0.20 * ratio_s + 0.10 * vol_s)

    reason = []
    if w < min_w:
        score *= 0.3
        reason.append("窄图")
    if sh < 10:
        score *= 0.45
        reason.append("偏糊")
    if flat < 12:
        score *= 0.5
        reason.append("画面单调")
    if fmt in ("GIF",):
        score *= 0.4
        reason.append("动图")
    if size_b < 25 * 1024 and px < 500_000:
        score *= 0.55
        reason.append("疑似表情包/图标")

    return {
        "file": os.path.basename(path),
        "path": os.path.abspath(path),
        "score": round(score, 1),
        "w": w, "h": h, "ratio": round(ratio, 3),
        "sharp": round(sh, 1),
        "bytes": size_b,
        "dhash": dh,
        "reason": "/".join(reason) if reason else "ok",
    }


def dedup(items, threshold=8):
    """按分数降序贪心去重，保留高分代表。"""
    kept, dropped = [], []
    for it in sorted(items, key=lambda x: -x["score"]):
        dup_of = None
        for k in kept:
            if hamming(it["dhash"], k["dhash"]) <= threshold:
                dup_of = k["file"]
                break
        if dup_of:
            it["reason"] = "与 %s 近似重复" % dup_of
            dropped.append(it)
        else:
            kept.append(it)
    return kept, dropped


def contact_sheet(items, out_path, cols=5, cell=260, max_n=30):
    """生成带编号的总览图，供人眼快速复核。"""
    items = items[:max_n]
    if not items:
        return None
    rows = (len(items) + cols - 1) // cols
    pad, label_h = 12, 34
    W = cols * cell + (cols + 1) * pad
    H = rows * (cell + label_h) + (rows + 1) * pad
    canvas = Image.new("RGB", (W, H), (24, 24, 26))
    dr = ImageDraw.Draw(canvas)
    fp = find_font(bold=False)
    try:
        font = ImageFont.truetype(fp, 20) if fp else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()

    for i, it in enumerate(items):
        r, c = divmod(i, cols)
        x = pad + c * (cell + pad)
        y = pad + r * (cell + label_h + pad)
        try:
            with Image.open(it["path"]) as im0:
                im0 = ImageOps.exif_transpose(im0) or im0
                im = im0.convert("RGB")
                im.thumbnail((cell, cell), Image.LANCZOS)
                bx = x + (cell - im.width) // 2
                by = y + (cell - im.height) // 2
                canvas.paste(im, (bx, by))
        except Exception:
            dr.rectangle([x, y, x + cell, y + cell], outline=(120, 40, 40), width=2)
        txt = "#%d  %.0f分" % (i + 1, it["score"])
        dr.text((x + 4, y + cell + 6), txt, font=font, fill=(230, 230, 230))

    canvas.save(out_path, "JPEG", quality=88)
    return out_path


def main():
    ap = argparse.ArgumentParser(description="给候选图打分、去重、剔废")
    ap.add_argument("--dir", required=True, help="店铺目录（含 raw/）")
    ap.add_argument("--raw", default="", help="候选图目录，默认 <dir>/raw")
    ap.add_argument("--min-score", type=float, default=50.0, help="及格线（默认 50）")
    ap.add_argument("--max", type=int, default=0, help="最多保留几张（0=不限）")
    ap.add_argument("--exclude", default="",
                    help="人工复核后剔除的图编号，如 12,24（对应 contact_sheet 上的 #N）")
    ap.add_argument("--dup-threshold", type=int, default=8, help="汉明距离阈值（默认 8）")
    args = ap.parse_args()

    d = os.path.abspath(args.dir)
    raw = args.raw or os.path.join(d, "raw")
    if not os.path.isdir(raw):
        print("[错误] 找不到目录：%s" % raw)
        return 1

    files = [os.path.join(raw, f) for f in sorted(os.listdir(raw))
             if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp"))]
    if not files:
        print("[错误] %s 里没有图片" % raw)
        return 1

    banner("选图 | %d 张候选" % len(files))
    items = [evaluate(p) for p in files]
    items = [i for i in items if i["score"] > 0]

    kept, dups = dedup(items, args.dup_threshold)
    good = [i for i in kept if i["score"] >= args.min_score]
    low = [i for i in kept if i["score"] < args.min_score]
    for i in low:
        i["reason"] = (i["reason"] + "/低于及格线") if i["reason"] != "ok" else "低于及格线"

    if args.max and len(good) > args.max:
        overflow, good = good[len(args.max):], good[:args.max]
        for i in overflow:
            i["reason"] = "超出数量上限"
        low += overflow

    # 人工复核剔除：编号对应上一次生成的 contact_sheet 上的 #N
    if args.exclude:
        ex = {int(x) for x in re.split(r"[,，\s]+", args.exclude.strip()) if x.strip().isdigit()}
        if ex:
            drop_these = [g for k, g in enumerate(good, 1) if k in ex]
            for it in drop_these:
                it["reason"] = "人工复核剔除"
            low += drop_these
            good = [g for k, g in enumerate(good, 1) if k not in ex]
            print("[复核] 剔除 %d 张：%s" % (len(drop_these), sorted(ex)))

    sheet = contact_sheet(good, os.path.join(d, "contact_sheet.jpg"))

    write_json(os.path.join(d, "selected.json"), {
        "store": os.path.basename(d),
        "picked": good,
        "dropped": dups + low,
        "counts": {"候选": len(files), "通过": len(good),
                   "重复": len(dups), "不合格": len(low)},
    })

    print("\n编号  分数  尺寸        清晰度  说明")
    print("-" * 58)
    for i, it in enumerate(good, 1):
        print("#%-3d %5.1f  %-10s %5.1f   %s"
              % (i, it["score"], "%dx%d" % (it["w"], it["h"]), it["sharp"], it["reason"]))

    print("\n[通过 %d]  [重复剔除 %d]  [不合格 %d]" % (len(good), len(dups), len(low)))
    if sheet:
        print("[总览] %s" % sheet)
    print("[清单] %s" % os.path.join(d, "selected.json"))

    if len(good) < 4:
        print("\n[!] 可用图不足 4 张，拼不出成套笔记。建议补采或用 --from-dir 导入实拍。")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
