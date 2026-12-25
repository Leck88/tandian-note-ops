#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tandian-note-ops 公共模块。

三件事：
1. 解释器自愈：WorkBuddy 环境里 `python` 往往是裸解释器，Pillow 装在另一个
   venv（如 ~/.workbuddy/binaries/python/envs/default/Scripts/python.exe）。
   直接 import PIL 会 ModuleNotFoundError，用户第一次跑就撞墙。
   这里在 import 阶段探测并自动转发到有依赖的解释器，用户无感。
2. 中文字体查找：跨 Windows / macOS / Linux。
3. 输出目录约定、JSON 读写、文本工具。

所有脚本的第一行必须是 `from common import *`，且 common 内部不得在顶层
import Pillow（否则自愈逻辑没机会执行）。
"""

import os
import re
import sys
import json
import shutil
import subprocess

# 让 Windows 控制台能正常打印中文
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "1.0.0"


# --------------------------------------------------------------------------
# 1. 解释器自愈
# --------------------------------------------------------------------------

def _norm(p):
    try:
        return os.path.normcase(os.path.realpath(p))
    except Exception:
        return os.path.normcase(p or "")


def _probe(py, module):
    """探测指定解释器能否 import 目标模块。"""
    try:
        r = subprocess.run(
            [py, "-c", "import %s" % module],
            capture_output=True, timeout=25,
        )
        return r.returncode == 0
    except Exception:
        return False


def _candidate_interpreters():
    """收集本机可能装了第三方包的 Python 解释器。"""
    cands = []

    pip = shutil.which("pip") or shutil.which("pip3")
    if pip:
        bindir = os.path.dirname(pip)
        for name in ("python.exe", "python3.exe", "python", "python3"):
            p = os.path.join(bindir, name)
            if os.path.isfile(p):
                cands.append(p)

    home = os.path.expanduser("~")
    envs = os.path.join(home, ".workbuddy", "binaries", "python", "envs")
    if os.path.isdir(envs):
        for venv in sorted(os.listdir(envs)):
            for rel in ("Scripts/python.exe", "bin/python", "bin/python3"):
                p = os.path.join(envs, venv, *rel.split("/"))
                if os.path.isfile(p):
                    cands.append(p)

    # 常见虚拟环境位置
    for rel in (".venv/Scripts/python.exe", ".venv/bin/python",
                "venv/Scripts/python.exe", "venv/bin/python"):
        p = os.path.join(os.getcwd(), *rel.split("/"))
        if os.path.isfile(p):
            cands.append(p)

    seen, out = set(), []
    for c in cands:
        k = _norm(c)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def ensure_runtime(modules=("PIL",)):
    """保证当前解释器可 import 指定模块，否则自动转发到可用解释器。

    仅在"当前解释器缺模块 + 找到了别的能用的解释器"时转发；
    都找不到则给出明确修复命令并退出码 3。
    """
    missing = []
    for m in modules:
        try:
            __import__(m)
        except Exception:
            missing.append(m)
    if not missing:
        return

    script = os.path.abspath(sys.argv[0])
    me = _norm(sys.executable)
    for py in _candidate_interpreters():
        if _norm(py) == me:
            continue
        if all(_probe(py, m) for m in missing):
            sys.stderr.write(
                "[runtime] 当前解释器缺 %s，已自动切换到 %s\n"
                % (",".join(missing), py)
            )
            sys.stderr.flush()
            rc = subprocess.call([py, script] + sys.argv[1:])
            sys.exit(rc)

    sys.stderr.write(
        "[runtime] 找不到含 %s 的解释器。请执行：\n"
        "    pip install pillow\n"
        "或指定解释器重跑。\n" % ",".join(missing)
    )
    sys.exit(3)


# --------------------------------------------------------------------------
# 2. 字体
# --------------------------------------------------------------------------

_FONT_CANDIDATES_BOLD = [
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/ZCOOLKuaiLe-Regular.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]

_FONT_CANDIDATES_REG = [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]


def find_font(bold=True):
    """返回一个可用的中文字体路径，找不到返回 None。"""
    env = os.environ.get("TANDIAN_FONT")
    if env and os.path.isfile(env):
        return env
    for c in (_FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REG):
        if os.path.isfile(c):
            return c
    return None


# --------------------------------------------------------------------------
# 3. 目录与 IO
# --------------------------------------------------------------------------

def ensure_dir(p):
    os.makedirs(p, exist_ok=True)
    return p


def read_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(p, obj):
    ensure_dir(os.path.dirname(os.path.abspath(p)))
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def safe_name(s, maxlen=40):
    """把店名变成可用作目录名的字符串。"""
    bad = '<>:"/\\|?*\n\r\t'
    out = "".join("_" if c in bad else c for c in (s or "")).strip(" .")
    return (out[:maxlen] or "untitled")


def store_dir(root, store, date=None):
    """<root>/<date>/<店名>/ 约定目录。"""
    import datetime
    d = date or datetime.date.today().isoformat()
    return os.path.join(root, d, safe_name(store))


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return "%.1f%s" % (n, unit)
        n /= 1024.0
    return "%.1fTB" % n


def banner(msg):
    print("\n" + "=" * 62)
    print(msg)
    print("=" * 62)


def lan_ip():
    """取真正能给手机访问的局域网 IP。

    坑：直接 UDP 探测常常拿到 172.19.x.x 这类 Docker/WSL 虚拟网卡地址，
    手机扫码根本连不上。这里按"像不像家用网段"打分挑选：
      192.168.x.x 优先，其次 10.x.x.x，172.16~31 直接排除（Docker 默认段）。
    """
    import socket

    cands = []

    # 方法一：UDP 探测（能拿到默认路由出口地址）
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        cands.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass

    # 方法二：枚举主机名解析出的所有 IPv4
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            cands.append(info[4][0])
    except Exception:
        pass

    def score(ip):
        if ip.startswith("127."):
            return -1
        if ip.startswith("192.168."):
            return 3
        if ip.startswith("10."):
            return 2
        if re.match(r"172\.(1[6-9]|2\d|3[01])\.", ip):
            return 0   # Docker / WSL / Hyper-V 默认段
        if ip.startswith("169.254."):
            return -1  # 链路本地，无效
        return 1

    cands = [c for c in cands if score(c) >= 0]
    if not cands:
        return "127.0.0.1"
    return max(dict.fromkeys(cands), key=score)


# --------------------------------------------------------------------------
# 4. 导入期自愈
#
# 放在模块末尾执行：任何脚本只要首行 `from common import *`，就会先完成
# 解释器检查/转发，之后脚本再 `from PIL import ...` 必然成功。
# 不依赖 Pillow 的脚本可设 TANDIAN_NO_BOOTSTRAP=1 跳过（如 probe.py）。
# --------------------------------------------------------------------------

if os.environ.get("TANDIAN_NO_BOOTSTRAP") != "1":
    ensure_runtime(["PIL"])


def open_path(p):
    """用系统默认程序打开文件，失败返回 False（不抛异常）。"""
    try:
        if os.name == "nt":
            os.startfile(p)          # noqa: S606  Windows 专用
        elif sys.platform == "darwin":
            import subprocess
            subprocess.Popen(["open", p])
        else:
            import subprocess
            subprocess.Popen(["xdg-open", p])
        return True
    except Exception:
        return False


def make_qr(url, out_path, open_after=True):
    """生成扫码用的二维码 PNG，返回文件路径。

    踩过的坑：qrcode 默认 border=1，静区只有一个模块宽，扫码器找不到
    二维码边界——尤其把 PNG 传到手机（微信会压缩）或者投在深色背景上，
    直接扫不出来。QR 规范要求静区 4 个模块，所以这里固定 border=4。

    同时把 box_size 拉到 20：URL 一般 24~30 字符，version 2~3，
    加上静区约 33~37 个模块，输出 660~740px。原来的 box_size=10
    只有 270px，缩略图状态下像素糊成一团。
    """
    import qrcode

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,  # 抗遮挡/压缩
        box_size=20,
        border=4,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    img.save(out_path)
    if open_after:
        open_path(out_path)
    return out_path
