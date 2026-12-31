#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""sync_weiyun.py —— 把本地日志 / 笔记 / 营销文档同步到微云

踩过的三个坑（都写在这里，免得下次再撞）：
1. connector-proxy 只认 Authorization 会 403，必须带上 X-WorkBuddy-MCP-Context。
   做法是从环境变量 CODEBUDDY_MCP_CONFIG 里把整个 headers 读出来。
2. 微云上传同名文件不会覆盖，会生成「重名副本」。更新云端文件必须先删再传。
3. delete 默认进回收站（delete_completely=false），所以删了还能捞回来，不用怕。

用法：
  python sync_weiyun.py --list                        # 列根目录
  python sync_weiyun.py --list <dir_key>              # 列子目录
  python sync_weiyun.py --find 探店项目               # 按名字找目录 key
  python sync_weiyun.py --upload 本地文件 --key <dir_key>
  python sync_weiyun.py --upload 本地目录 --key <dir_key> [--match 正则]
  python sync_weiyun.py --logs --key <dir_key>        # 上传工作日志 *.md
"""
import argparse
import glob
import json
import os
import re
import sys
import time

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _ensure_requests():
    """requests 只装在 WorkBuddy 的 venv 里，裸 python 跑会 ModuleNotFoundError。

    这里探测一下，缺了就自动转发到带 requests 的解释器，用户不用管。
    """
    try:
        import requests  # noqa: F401
        return
    except Exception:
        pass
    import subprocess
    cands = []
    for pat in ("~/.workbuddy/binaries/python/envs/*/Scripts/python.exe",
                "~/.workbuddy/binaries/python/envs/*/bin/python3"):
        cands += glob.glob(os.path.expanduser(pat))
    for py in cands:
        try:
            r = subprocess.run([py, "-c", "import requests"],
                               capture_output=True, timeout=20)
            if r.returncode == 0:
                sys.stderr.write("[runtime] 当前解释器缺 requests，已切换到 %s\n" % py)
                sys.exit(subprocess.call([py, os.path.abspath(sys.argv[0])]
                                         + sys.argv[1:]))
        except Exception:
            continue
    sys.stderr.write("缺少 requests 库，请先 pip install requests\n")
    sys.exit(3)


def _load_uploader():
    """找到 tencent-weiyun skill 的脚本目录并导入。

    目录名带 hash，硬编码会失效，所以用 glob 通配。
    """
    pat = os.path.expanduser(
        "~/.workbuddy/plugins/cache/*/tencent-weiyun/*/skills/weiyun/scripts")
    hits = glob.glob(pat)
    if not hits:
        raise SystemExit("找不到微云 skill 脚本目录：%s" % pat)
    sys.path.insert(0, hits[0])
    import upload_to_weiyun as U          # noqa: E402
    return U


def proxy():
    """解析 connector-proxy 的 url 和完整 headers。"""
    raw = os.environ.get("CODEBUDDY_MCP_CONFIG")
    if not raw:
        raise SystemExit("缺少环境变量 CODEBUDDY_MCP_CONFIG，无法访问微云")
    cfg = json.loads(raw)
    srv = cfg["mcpServers"]["tencent-weiyun"]
    headers = dict(srv["headers"])
    headers["Content-Type"] = "application/json"
    return srv["url"], headers


def list_dir(U, url, h, key=None):
    args = {"limit": 50}
    if key:
        args["dir_key"] = key
    return U.mcp_call(url, h, "weiyun.list", args)


def find_key_by_name(U, url, h, name, parent=None):
    """在指定父目录下按名字找子目录 key。"""
    r = list_dir(U, url, h, parent)
    for d in r.get("dir_list", []):
        if d.get("dir_name") == name:
            return d["dir_key"]
    return None


def find_existing(U, url, h, key, filename):
    """查云端同目录下有没有同名文件，返回 file_id 或 None。"""
    try:
        r = list_dir(U, url, h, key)
    except Exception:
        return None
    for f in r.get("file_list", []):
        if f.get("file_name") == filename or f.get("filename") == filename:
            return f.get("file_id")
    return None


def upload_one(U, url, h, key, path, name=None):
    """上传一个文件；云端有同名就先删（进回收站）再传。"""
    name = name or os.path.basename(path)
    # 如果指定了新名字，复制一份到临时名再传
    if name != os.path.basename(path):
        tmp = os.path.join(os.path.dirname(path), name)
        if not os.path.exists(tmp):
            import shutil
            shutil.copyfile(path, tmp)
        path = tmp

    old = find_existing(U, url, h, key, name)
    if old:
        try:
            U.mcp_call(url, h, "weiyun.delete",
                       {"file_list": [{"file_id": old, "pdir_key": key}],
                        "delete_completely": False})
            print("    · 云端有同名，已移入回收站")
        except Exception as e:
            print("    ! 删除旧文件失败：%s" % e)

    r = U.upload_file(path, url, h, pdir_key=key)
    return r


def cmd_list(U, url, h, key):
    r = list_dir(U, url, h, key)
    print("\n目录：%s" % (key or "（根目录）"))
    for d in r.get("dir_list", []):
        print("  [目录] %-28s  %s" % (d["dir_name"], d["dir_key"]))
    for f in r.get("file_list", []):
        print("  [文件] %-28s  %s" % (f.get("filename") or f.get("file_name", "?"),
                                       f.get("file_id", "")))
    if not r.get("dir_list") and not r.get("file_list"):
        print("  （空）")


def main():
    ap = argparse.ArgumentParser(description="同步本地日志/笔记到微云")
    ap.add_argument("--list", nargs="?", const="", default=None,
                    help="列目录；不带值列根目录")
    ap.add_argument("--find", default="", help="按名字找目录 key")
    ap.add_argument("--parent", default="", help="配合 --find：在哪个父目录下找")
    ap.add_argument("--upload", default="", help="本地文件或目录")
    ap.add_argument("--key", default="", help="微云目标目录 dir_key")
    ap.add_argument("--name", default="", help="云端文件名（重命名用）")
    ap.add_argument("--match", default=r"\.(md|txt|json|jpg|jpeg|png)$",
                    help="上传目录时的文件名正则")
    ap.add_argument("--logs", action="store_true", help="上传工作日志 *.md")
    ap.add_argument("--mkdir", default="", help="在 --key 指定的父目录下新建文件夹")
    ap.add_argument("--logs-dir", default=".workbuddy/memory",
                    help="日志目录（默认 .workbuddy/memory）")
    args = ap.parse_args()

    _ensure_requests()
    U = _load_uploader()
    url, h = proxy()

    if args.list is not None:
        cmd_list(U, url, h, args.list or None)
        return 0

    if args.find:
        key = find_key_by_name(U, url, h, args.find, args.parent or None)
        if key:
            print("%s -> %s" % (args.find, key))
            return 0
        print("没找到目录：%s" % args.find)
        return 1

    if args.mkdir:
        if not args.key:
            print("需要 --key <父目录key> 配合 --mkdir")
            return 1
        existing = find_key_by_name(U, url, h, args.mkdir, args.key)
        if existing:
            print("目录已存在：%s -> %s" % (args.mkdir, existing))
            return 0
        r = U.mcp_call(url, h, "weiyun.create_dir",
                       {"dir_name": args.mkdir, "pdir_key": args.key})
        print("已创建：%s" % args.mkdir)
        print(json.dumps(r, ensure_ascii=False)[:400])
        return 0

    if not args.key:
        print("需要 --key <微云目录key>，先用 --list 看一下")
        return 1

    # 收集文件
    files = []
    if args.logs:
        d = args.logs_dir
        if not os.path.isdir(d):
            print("日志目录不存在：%s" % d)
            return 1
        files = [os.path.join(d, f) for f in sorted(os.listdir(d))
                 if f.endswith(".md")]
    elif args.upload:
        p = args.upload
        if os.path.isfile(p):
            files = [p]
        elif os.path.isdir(p):
            pat = re.compile(args.match, re.I)
            files = [os.path.join(p, f) for f in sorted(os.listdir(p))
                     if pat.search(f) and os.path.isfile(os.path.join(p, f))]
        else:
            print("路径不存在：%s" % p)
            return 1

    if not files:
        print("没有要上传的文件")
        return 1

    print("\n目标目录：%s" % args.key)
    print("共 %d 个文件" % len(files))
    print("-" * 56)
    ok, fail = 0, []
    for i, f in enumerate(files, 1):
        name = args.name if (args.name and len(files) == 1) else None
        print("[%d/%d] %s" % (i, len(files), os.path.basename(f)))
        try:
            upload_one(U, url, h, args.key, f, name)
            ok += 1
            print("    -> OK")
        except Exception as e:
            fail.append((f, str(e)))
            print("    -> 失败：%s" % e)
        time.sleep(0.2)

    print("-" * 56)
    print("成功 %d / %d" % (ok, len(files)))
    if fail:
        for f, e in fail:
            print("  失败：%s : %s" % (os.path.basename(f), e))
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
