# -*- coding: utf-8 -*-
"""探店照片调色（tone_photo.py）：针对餐厅顶灯偏冷、食物发灰的问题做本地批处理。

手机在餐厅白光下拍菜，几乎一定偏冷、中间调发灰——肉是灰褐不是酱红，
炸皮是土黄不是金黄。这不是"画质不够"，是白平衡和中间调的问题，调色比
AI 增强有效得多，而且本地跑 18 张只要十几秒。

预设
  warm    暖食   自然暖调，最稳，适合绝大多数菜品（认不出来的兜底）
  rich    浓郁   高对比中饱和，深色酱汁菜（牛腩/红烧/啫啫/牛河）
  crisp   酥脆   炸物专用：提亮为主、饱和几乎不加。炸物本身就金黄，
                 再加饱和会发橙，虾会变成"番茄色"
  clean   清爽   偏冷白净，清蒸鱼/蒸龙虾/汤/紫甘蓝

用法
  python tone_photo.py --src 原图 --out 修图后 --preset auto --no-dup
  python tone_photo.py --src 原图 --out 试色 --preset all --only 02脆皮牛腩
  python tone_photo.py --src 原图 --out 修图后 --preset rich --only 红烧

--preset auto 会按文件名里的菜名自动选预设（见 AUTO 表），新菜名认不出就走 warm。
加菜系时把菜名关键词补进 AUTO 即可。
"""
import argparse
import os
import sys

from PIL import Image, ImageEnhance, ImageFilter, ImageOps


# ---------- 预设参数 ----------
# temp   色温  >1 偏暖，<1 偏冷
# tint   色调  >1 偏洋红（去绿），<1 偏绿
# bright 亮度
# contrast 对比
# sat    饱和度
# gamma  中间调提亮（<1 提亮，压暗高光侧）
# shadow 阴影抬升 0~1
# sharpen 锐化强度
# vignette 暗角强度 0~1
PRESETS = {
    "warm": dict(temp=1.048, tint=1.014, bright=1.045, contrast=1.085,
                 sat=1.110, gamma=0.93, shadow=0.10, sharpen=1.25, vignette=0.22),
    "rich": dict(temp=1.052, tint=1.024, bright=1.032, contrast=1.120,
                 sat=1.155, gamma=0.91, shadow=0.15, sharpen=1.38, vignette=0.30),
    # 炸物专用：本身就金黄，再加饱和会发橙，所以提亮为主、饱和几乎不加
    "crisp": dict(temp=1.022, tint=1.008, bright=1.068, contrast=1.105,
                  sat=1.045, gamma=0.90, shadow=0.14, sharpen=1.45, vignette=0.24),
    "clean": dict(temp=0.988, tint=1.010, bright=1.068, contrast=1.055,
                  sat=1.065, gamma=0.89, shadow=0.12, sharpen=1.28, vignette=0.14),
}

# 按菜品自动分配预设：深色酱汁→浓郁，炸物→酥脆，清蒸/汤→清爽，其余暖食
AUTO = [
    (("椒盐", "炸虾", "藕夹"), "crisp"),
    (("脆皮牛腩", "红烧", "啫啫", "牛河", "黑米炒饭", "焗鸡"), "rich"),
    (("老鸽汤", "清蒸", "藤椒", "蒸龙虾", "紫甘蓝"), "clean"),
]


def pick(fname):
    """按文件名里的菜名选预设，认不出来就走暖食（最稳）。"""
    for keys, pr in AUTO:
        if any(k in fname for k in keys):
            return pr
    return "warm"


def apply_temp(img, k):
    """色温：整体乘通道系数（暖=红蓝多、蓝少）。"""
    if abs(k - 1.0) < 1e-6:
        return img
    r, g, b = img.split()
    d = (k - 1.0)
    r = r.point(lambda v: min(255, int(v * (1 + d * 1.10))))
    b = b.point(lambda v: min(255, int(v * (1 - d * 1.35))))
    return Image.merge("RGB", (r, g, b))


def apply_tint(img, k):
    """色调：洋红/绿。>1 压绿提洋红，解决菜叶发黄发绿。"""
    if abs(k - 1.0) < 1e-6:
        return img
    r, g, b = img.split()
    d = (k - 1.0)
    g = g.point(lambda v: max(0, int(v * (1 - d * 1.5))))
    r = r.point(lambda v: min(255, int(v * (1 + d * 0.55))))
    b = b.point(lambda v: min(255, int(v * (1 + d * 0.55))))
    return Image.merge("RGB", (r, g, b))


def apply_gamma(img, g):
    if abs(g - 1.0) < 1e-6:
        return img
    lut = [min(255, int(255 * ((i / 255.0) ** g))) for i in range(256)]
    return img.point(lut * 3)


def lift_shadow(img, amt):
    """抬阴影：把最暗处提起来，保留细节，避免死黑。"""
    if amt <= 0:
        return img
    lut = []
    for i in range(256):
        v = i / 255.0
        out = v + amt * (1.0 - v) ** 2 * 0.55
        lut.append(min(255, int(out * 255)))
    return img.point(lut * 3)


def add_vignette(img, amt):
    """暗角：边缘压暗，让视线回到菜品。"""
    if amt <= 0:
        return img
    w, h = img.size
    # 用低分辨率遮罩再放大，速度快且过渡平滑
    sw, sh = max(2, w // 24), max(2, h // 24)
    mask = Image.new("L", (sw, sh), 0)
    px = mask.load()
    cx, cy = sw / 2.0, sh / 2.0
    maxd = (cx ** 2 + cy ** 2) ** 0.5
    for y in range(sh):
        for x in range(sw):
            d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 / maxd
            # d 在 0.55 之后开始压暗，最多压到 1-amt
            t = max(0.0, (d - 0.55) / 0.45)
            px[x, y] = int(255 * (1 - amt * t * t))
    mask = mask.resize((w, h), Image.BICUBIC)
    dark = ImageEnhance.Brightness(img).enhance(1.0 - amt * 0.55)
    # mask 255=中心保留原图，0=边缘用压暗版
    out = Image.composite(img, dark, mask)
    return out


def tone(path, preset):
    p = PRESETS[preset]
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")

    im = apply_temp(im, p["temp"])
    im = apply_tint(im, p["tint"])
    im = apply_gamma(im, p["gamma"])
    im = lift_shadow(im, p["shadow"])

    im = ImageEnhance.Brightness(im).enhance(p["bright"])
    im = ImageEnhance.Contrast(im).enhance(p["contrast"])
    im = ImageEnhance.Color(im).enhance(p["sat"])

    # 锐化：先轻微锐化轮廓，再叠一层细节
    im = im.filter(ImageFilter.UnsharpMask(radius=1.8, percent=int(70 * p["sharpen"]), threshold=3))

    im = add_vignette(im, p["vignette"])
    return im


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="源目录")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--preset", default="warm",
                    choices=list(PRESETS) + ["all", "auto"],
                    help="调色预设，all=三种都出，auto=按菜名自动选")
    ap.add_argument("--only", default="", help="只处理文件名含该字符串的图")
    ap.add_argument("--quality", type=int, default=92)
    ap.add_argument("--no-dup", action="store_true", help="跳过文件名含_重复的图")
    a = ap.parse_args()

    presets = list(PRESETS) if a.preset == "all" else [a.preset]
    files = sorted(f for f in os.listdir(a.src)
                   if f.lower().endswith((".jpg", ".jpeg", ".png")))
    if a.only:
        keys = [k.strip() for k in a.only.split(",") if k.strip()]
        files = [f for f in files if any(k in f for k in keys)]
    if a.no_dup:
        files = [f for f in files if "_重复" not in f]

    if not files:
        print("没找到可处理的图片")
        return 1

    total = 0
    for pr in presets:
        d = os.path.join(a.out, pr) if len(presets) > 1 else a.out
        os.makedirs(d, exist_ok=True)
        for f in files:
            use = pick(f) if pr == "auto" else pr
            out = os.path.join(d, os.path.splitext(f)[0] + ".jpg")
            im = tone(os.path.join(a.src, f), use)
            im.save(out, "JPEG", quality=a.quality, optimize=True,
                    progressive=True, subsampling=1)
            total += 1
            print("  [%s] %s  %dx%d" % (use, f, im.size[0], im.size[1]))
    print("\n完成 %d 张 -> %s" % (total, os.path.abspath(a.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
