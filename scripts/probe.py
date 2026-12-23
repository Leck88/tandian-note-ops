#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""环境探针：先确认能不能跑，别猜。

输出结论：
  [A] 全流程可用        —— 直接开跑
  [B] 缺依赖            —— 按提示装一个包即可
  [C] 网络受限          —— 只能手工喂图 + 写文案
  [D] 字体缺失          —— 能拼图但封面中文会变方框

用法：
  python probe.py
"""

import os
import sys
import ssl
import json
import shutil
import subprocess
import urllib.request
import urllib.parse

# 探针本身不触发解释器自愈（否则看不出当前解释器的真实状态）
os.environ["TANDIAN_NO_BOOTSTRAP"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402

ssl._create_default_https_context = ssl._create_unverified_context

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

results = []


def check(name, ok, detail, hint=""):
    results.append({"name": name, "ok": ok, "detail": detail, "hint": hint})
    mark = "OK" if ok else "!!"
    print("  [%s] %-14s %s" % (mark, name, detail))


def has(mod):
    try:
        __import__(mod)
        return True
    except Exception:
        return False


def net(url, timeout=8):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, len(r.read(2048))
    except Exception as e:
        return 0, str(type(e).__name__)


def main():
    common.banner("环境探针")
    print("Python %s" % sys.version.split()[0])
    print("解释器   %s\n" % sys.executable)

    # 1 依赖
    p_ok = has("PIL")
    q_ok = has("qrcode")
    check("Pillow", p_ok, "可用" if p_ok else "缺失（拼图/封面必需）",
          "pip install pillow")
    check("qrcode", q_ok, "可用" if q_ok else "缺失（只影响送手机的二维码）",
          "pip install qrcode")

    # 2 解释器自愈能力
    if not p_ok:
        cands = common._candidate_interpreters()
        alt = [c for c in cands if common._probe(c, "PIL")]
        check("解释器自愈", bool(alt),
              ("找到可用解释器 %s" % alt[0]) if alt else "本机没有装了 Pillow 的解释器",
              "")

    # 3 字体
    fp = common.find_font(bold=True)
    check("中文字体", bool(fp), fp or "未找到中文字体，封面文字会显示成方块",
          "Windows 装微软雅黑；Linux 装 fonts-noto-cjk")

    # 4 网络
    s1, d1 = net("https://cn.bing.com/images/async?q=test&count=5")
    check("Bing 图片源", bool(s1), "可达 %s" % d1 if s1 else "不可达 %s" % d1)

    s2, d2 = net("https://cn.bing.com/search?q=test")
    check("Bing 网页源", bool(s2), "可达 %s" % d2 if s2 else "不可达 %s" % d2,
          "网页源用于实体消歧，不可达则品类识别会退化为猜")

    # 5 局域网（送手机）
    ip = common.lan_ip()
    check("局域网地址", not ip.startswith("127."), ip,
          "没连 WiFi 的话手机扫不到，只能用数据线或网盘")

    # 6 小红书 CDP（可选）
    cdp = 0
    try:
        req = urllib.request.Request("http://127.0.0.1:9222/json/version")
        with urllib.request.urlopen(req, timeout=2) as r:
            cdp = 1 if r.status == 200 else 0
    except Exception:
        pass
    check("小红书 CDP", bool(cdp), "端口 9222 可用" if cdp else "未开启（可选，不影响主流程）")

    # 结论
    critical_ok = p_ok or any(common._probe(c, "PIL") for c in common._candidate_interpreters())
    if critical_ok and s1:
        level, desc = "A", "全流程可用"
    elif not critical_ok:
        level, desc = "B", "缺 Pillow，按上面的命令装一下"
    elif not s1:
        level, desc = "C", "图片源不可达，只能手工喂图 + 写文案"
    elif not fp:
        level, desc = "D", "字体缺失，封面中文会乱码"
    else:
        level, desc = "A", "全流程可用"

    common.banner("结论：[%s] %s" % (level, desc))
    print(json.dumps({"level": level, "desc": desc,
                      "python": sys.executable,
                      "checks": results}, ensure_ascii=False, indent=2))
    return 0 if level == "A" else 1


if __name__ == "__main__":
    sys.exit(main())
