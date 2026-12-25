#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给扫码服务放行 Windows 防火墙（自动提权）。

为什么需要这个：

    手机扫码后打不开，八成不是二维码的问题，是防火墙。脚本会自动切换到
    自己的 Python 解释器（~/.workbuddy/binaries/python/envs/default），
    而 Windows 防火墙里只有 WorkBuddy 自带 vendor python 的放行规则，
    程序路径不匹配 → 入站连接被按"未知程序"拦掉。

    所以这里按**端口段**放行，不绑定程序路径：以后解释器换了、Python
    升级了，规则依然有效。

用法：

    python scripts/fix_firewall.py

    会弹一次 UAC，点"是"即可。只需跑一次，之后长期有效。
"""

import ctypes
import os
import subprocess
import sys

RULE = "tandian-note-ops 扫码服务"
PORTS = "8787-8820"


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def elevate():
    """以管理员身份重新启动自己。UAC 弹窗由系统出，用户可拒绝。"""
    script = os.path.abspath(__file__)
    ret = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, '"%s"' % script, None, 1
    )
    # > 32 表示成功启动（含用户点"是"之后）
    return ret > 32


def rule_exists():
    try:
        out = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", "name=%s" % RULE],
            capture_output=True, text=True, encoding="gbk", errors="ignore",
        ).stdout
        return RULE in out
    except Exception:
        return False


def add_rule():
    cmd = [
        "netsh", "advfirewall", "firewall", "add", "rule",
        "name=%s" % RULE,
        "dir=in", "action=allow", "protocol=TCP",
        "localport=%s" % PORTS,
        "profile=private,public",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="gbk", errors="ignore")
    return r.returncode == 0, (r.stdout or "") + (r.stderr or "")


def main():
    if os.name != "nt":
        print("这个脚本只处理 Windows 防火墙；macOS/Linux 一般不需要。")
        return 0

    if not is_admin():
        print("需要管理员权限，正在请求提权（会弹 UAC，点“是”即可）……")
        if not elevate():
            print("\n提权被取消。也可以手动执行下面这条命令：")
            print('  netsh advfirewall firewall add rule name="%s" dir=in '
                  'action=allow protocol=TCP localport=%s profile=private,public'
                  % (RULE, PORTS))
            return 1
        return 0

    # 已提权
    if rule_exists():
        print("规则已存在：%s（TCP %s 已放行）" % (RULE, PORTS))
    else:
        ok, out = add_rule()
        if ok:
            print("已放行：TCP %s（入站，专用+公用网络）" % PORTS)
        else:
            print("添加失败：\n%s" % out.strip())
            return 1

    print("\n现在手机可以正常访问了。下次启动扫码服务时会直接生效。")
    # 提权窗口是独立的，等用户看完再关
    try:
        input("按回车关闭……")
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
