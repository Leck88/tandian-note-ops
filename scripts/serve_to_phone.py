#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""送手机：本地起一个网页，手机扫码就能把图和文案存进相册。

为什么不用网盘/微信传输：
  网盘要登录、微信会压缩画质、AirDroid 要装 App。这里走局域网直连，
  图片是原始字节，扫码即用，不经过任何第三方。

页面能力：
  · 图片网格 + 点开放大
  · 长按图片直接存相册（iOS/Android 通用）
  · 一键复制文案（标题+正文+标签）
  · 打包下载 zip（安卓/桌面更顺手）

用法：
  python serve_to_phone.py --dir ./output/2026-12-23/某店
  python serve_to_phone.py --dir ... --port 8787 --minutes 30

注意：手机和电脑要在同一个 WiFi；Windows 首次运行可能弹防火墙提示，选"允许"。
"""

from common import *  # noqa: F401,F403

import io
import re
import time
import socket
import zipfile
import argparse
import threading
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ensure_runtime(["PIL"])

import qrcode  # noqa: E402

# 局域网 IP 用 common.lan_ip()：它会排除 Docker/WSL 虚拟网卡，
# 否则会拿到 172.19.x.x 这类手机连不上的地址。


def pick_port(start=8787, tries=20):
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    return start


def gather(d):
    """收集要送的东西：成品图 + 文案。"""
    outdir = os.path.join(d, "成品")
    imgs = []
    if os.path.isdir(outdir):
        imgs = sorted(f for f in os.listdir(outdir) if f.lower().endswith(".jpg"))
    if not imgs:  # 兼容没有成品目录的情况
        outdir = os.path.join(d, "raw")
        if os.path.isdir(outdir):
            imgs = sorted(f for f in os.listdir(outdir) if f.lower().endswith((".jpg", ".png")))

    note = ""
    np = os.path.join(d, "note.txt")
    if os.path.isfile(np):
        with open(np, encoding="utf-8") as f:
            note = f.read()
    return outdir, imgs, note


GALLERY = """<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>__TITLE__</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:#141416;color:#eee;font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
header{position:sticky;top:0;z-index:9;background:rgba(20,20,22,.94);backdrop-filter:blur(10px);
padding:14px 16px;border-bottom:1px solid #2a2a2e}
h1{margin:0 0 4px;font-size:17px;font-weight:600}
.sub{color:#8a8a90;font-size:12px}
.bar{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}
button,a.btn{flex:1;min-width:110px;padding:10px 12px;border:0;border-radius:9px;font-size:14px;
font-weight:600;background:#c41e2a;color:#fff;text-decoration:none;text-align:center;cursor:pointer}
a.btn2{background:#2c2c31;color:#eee}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:3px;padding:3px}
.cell{position:relative;aspect-ratio:3/4;overflow:hidden;background:#222;border-radius:3px}
.cell img{width:100%;height:100%;object-fit:cover;display:block}
.cell .no{position:absolute;left:5px;top:5px;background:rgba(0,0,0,.65);color:#fff;
font-size:11px;padding:1px 6px;border-radius:4px}
.cell.cover{grid-column:span 2;grid-row:span 2;aspect-ratio:3/4}
.viewer{position:fixed;inset:0;background:#000;z-index:99;display:none;
flex-direction:column;align-items:center;justify-content:center}
.viewer.on{display:flex}
.viewer img{max-width:100%;max-height:82vh;object-fit:contain}
.viewer .nav{display:flex;gap:26px;padding:18px;color:#fff;font-size:15px}
.viewer .nav span{cursor:pointer;opacity:.85;padding:6px 14px;background:#242428;border-radius:8px}
.close{position:absolute;top:12px;right:16px;color:#fff;font-size:26px;cursor:pointer}
.tip{margin:12px 16px 24px;padding:12px 14px;background:#1d1d21;border-radius:10px;
color:#a8a8b0;font-size:12.5px;line-height:1.7}
.tip b{color:#ff8b93}
.note{margin:12px 16px;padding:14px;background:#1d1d21;border-radius:10px;
white-space:pre-wrap;font-size:13.5px;color:#d8d8de;max-height:240px;overflow:auto}
</style></head><body>
<header>
  <h1>__TITLE__</h1>
  <div class="sub">__COUNT__ 张图 · 扫码已连通</div>
  <div class="bar">
    <a class="btn" href="/zip">打包下载</a>
    <button class="btn btn2" onclick="copyNote()">复制文案</button>
  </div>
</header>
<div class="grid">__CELLS__</div>
<div class="tip">
  <b>存图方法：</b>点开图片后 <b>长按 → 存储到相册</b>（iPhone 长按图出现菜单，选"存储到照片"）。<br>
  安卓可直接点"打包下载"，解压后在相册里批量导入。
</div>
<div class="note" id="nt">__NOTE__</div>
<div class="viewer" id="vw" onclick="if(event.target.id==='vw')close()">
  <span class="close" onclick="close()">×</span>
  <img id="vimg" src="">
  <div class="nav"><span onclick="step(-1)">← 上一张</span><span id="vno"></span>
  <span onclick="step(1)">下一张 →</span></div>
</div>
<script>
var IMGS=__IMGS__, cur=0;
function open_(i){cur=i;show();document.getElementById('vw').classList.add('on')}
function show(){document.getElementById('vimg').src=IMGS[cur].u;
document.getElementById('vno').textContent=(cur+1)+' / '+IMGS.length}
function step(d){cur=(cur+d+IMGS.length)%IMGS.length;show()}
function close(){document.getElementById('vw').classList.remove('on')}
function copyNote(){
  var t=document.getElementById('nt').innerText;
  if(navigator.clipboard){navigator.clipboard.writeText(t).then(ok,fb)}else{fb()}
  function ok(){alert('文案已复制，去小红书粘贴即可')}
  function fb(){var a=document.createElement('textarea');a.value=t;document.body.appendChild(a);
  a.select();document.execCommand('copy');a.remove();alert('文案已复制')}
}
document.addEventListener('touchstart',function(e){var x=e.touches[0].clientX;
document.body.dataset.x=x},false);
document.addEventListener('touchend',function(e){if(!document.getElementById('vw').classList.contains('on'))return;
var dx=e.changedTouches[0].clientX-(+document.body.dataset.x||0);
if(Math.abs(dx)>50)step(dx<0?1:-1)},false);
</script></body></html>"""


def build_page(title, imgs, note):
    cells = []
    for i, f in enumerate(imgs):
        u = "/img/" + urllib.parse.quote(f)
        cls = "cell cover" if i == 0 else "cell"
        cells.append(
            '<div class="%s" onclick="open_(%d)"><img src="%s" loading="lazy" alt="">'
            '<span class="no">%d</span></div>' % (cls, i, u, i + 1))
    js_imgs = "[" + ",".join(
        '{"u":"/img/%s"}' % urllib.parse.quote(f) for f in imgs) + "]"
    esc = lambda s: (s or "").replace("&", "&amp;").replace("<", "&lt;")
    return (GALLERY.replace("__TITLE__", esc(title))
            .replace("__COUNT__", str(len(imgs)))
            .replace("__CELLS__", "".join(cells))
            .replace("__IMGS__", js_imgs)
            .replace("__NOTE__", esc(note)))


def make_handler(outdir, imgs, note, title):
    page = build_page(title, imgs, note).encode("utf-8")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass  # 静默，避免刷屏

        def _send(self, data, ctype, extra=None):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(data)
            except Exception:
                pass

        def do_GET(self):
            p = urllib.parse.unquote(self.path.split("?")[0])

            if p == "/":
                return self._send(page, "text/html; charset=utf-8")

            if p == "/note.txt":
                return self._send(note.encode("utf-8"),
                                  "text/plain; charset=utf-8",
                                  {"Content-Disposition":
                                   'attachment; filename="note.txt"'})

            if p == "/zip":
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
                    for f in imgs:
                        fp = os.path.join(outdir, f)
                        if os.path.isfile(fp):
                            z.write(fp, f)
                    if note:
                        z.writestr("文案.txt", note)
                return self._send(
                    buf.getvalue(), "application/zip",
                    {"Content-Disposition":
                     'attachment; filename="tandian.zip"'})

            if p.startswith("/img/"):
                name = p[5:]
                fp = os.path.join(outdir, os.path.basename(name))
                if os.path.isfile(fp):
                    with open(fp, "rb") as f:
                        return self._send(f.read(), "image/jpeg")
                return self._send(b"not found", "text/plain", )

            self.send_response(404)
            self.end_headers()

    return H


def main():
    ap = argparse.ArgumentParser(description="二维码送手机")
    ap.add_argument("--dir", required=True, help="店铺目录")
    ap.add_argument("--port", type=int, default=0, help="端口（默认自动挑）")
    ap.add_argument("--minutes", type=int, default=60, help="服务存活分钟数（默认 60）")
    ap.add_argument("--title", default="", help="页面标题，默认取目录名")
    args = ap.parse_args()

    d = os.path.abspath(args.dir)
    outdir, imgs, note = gather(d)
    if not imgs:
        print("[错误] %s 里没有可发送的图片" % d)
        return 1

    port = args.port or pick_port()
    ip = lan_ip()
    url = "http://%s:%d" % (ip, port)
    title = args.title or os.path.basename(d)

    banner("送手机 | %s" % title)
    print("成品图 %d 张   文案 %s" % (len(imgs), "已附带" if note else "无"))

    if ip.startswith("127."):
        print("\n[!] 没拿到局域网 IP，可能没连 WiFi。手机将无法访问。")

    # 二维码：先出 PNG 并自动打开（660px、静区 4 模块，直接扫屏幕），
    # 终端 ASCII 只作备用——它依赖终端字体行高，深色主题下经常扫不出。
    print("\n手机扫码地址:  %s" % url)
    qrp = os.path.join(d, "扫码送手机.png")
    make_qr(url, qrp)
    qr = qrcode.QRCode(border=1, box_size=10)
    qr.add_data(url)
    qr.make(fit=True)
    try:
        qr.print_ascii(invert=True)
    except Exception:
        pass

    print("\n二维码图片:    %s" % qrp)
    print("提示: 手机需与电脑同一 WiFi。")
    print("      扫码后打不开？多半是 Windows 防火墙拦了入站，")
    print("      跑一次 scripts/fix_firewall.py（会弹 UAC，点“是”），只需跑一次。")
    print("服务 %d 分钟后自动停止，或按 Ctrl+C 结束。\n" % args.minutes)

    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(outdir, imgs, note, title))
    srv.daemon_threads = True

    def shutdown_later():
        time.sleep(max(1, args.minutes) * 60)
        print("\n[到时] 自动停止服务")
        srv.shutdown()

    threading.Thread(target=shutdown_later, daemon=True).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[停止] 服务已关闭")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
