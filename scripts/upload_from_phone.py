#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""收图：手机扫码打开网页，把相册照片直接传进电脑目录。

为什么不做云相册：
  网盘要登录、要上传再下载；微信"原图"有大小限制且会重命名；
  云相册（iCloud/谷歌相册）在国内还受网络限制。这里走局域网直连，
  手机浏览器选图即传，字节原样落盘，不经第三方、不压缩、不登录。

页面能力：
  · 一次多选，逐张上传并显示进度
  · 直接调相机拍（适合现场补门头图）
  · 已传列表缩略预览，传完立刻能确认对不对

用法：
  python upload_from_phone.py --dir "./图片素材/e格私厨"
  python upload_from_phone.py --dir ... --port 8801 --minutes 30

注意：手机和电脑要在同一个 WiFi；Windows 首次运行可能弹防火墙提示，选"允许"。
"""

from common import *  # noqa: F401,F403

import re
import time
import json
import socket
import argparse
import threading
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ensure_runtime(["PIL"])

import qrcode  # noqa: E402

# 单张上限：手机直出原图一般 3~12MB，留足余量
MAX_BYTES = 60 * 1024 * 1024

# 允许的图片类型，用文件头校验，不只看扩展名
SIG = {
    b"\xff\xd8\xff": "jpg",
    b"\x89PNG\r\n\x1a\n": "png",
    b"GIF8": "gif",
    b"BM": "bmp",
}
HEIC_SIG = (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc")


def pick_port(start=8801, tries=20):
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    return start


def sniff(data):
    """返回 (扩展名, 是否为 heic)。认不出就返回 (None, False)。"""
    for sig, ext in SIG.items():
        if data.startswith(sig):
            return ext, False
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", False
    head = data[:32]
    if any(h in head for h in HEIC_SIG):
        return "heic", True
    return None, False


def safe_name(raw, ext, seq):
    """把手机传来的文件名整理成安全且可排序的名字。"""
    base = os.path.basename(urllib.parse.unquote(raw or ""))
    base = re.sub(r"[^\w\u4e00-\u9fa5.-]+", "_", base).strip("._") or "photo"
    base = os.path.splitext(base)[0][:40]
    return "%s_%02d_%s.%s" % (time.strftime("%Y%m%d-%H%M%S"), seq, base, ext)


PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>传照片到电脑</title>
<style>
  :root{
    --bg:#12100e; --card:#1d1a17; --line:#332d27;
    --txt:#f2ece4; --dim:#a2968a; --accent:#e8722c; --ok:#4caf7d; --err:#e05a4e;
  }
  *{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
  body{
    margin:0;padding:20px 16px calc(28px + env(safe-area-inset-bottom));
    background:var(--bg);color:var(--txt);
    font:16px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
  }
  h1{margin:0 0 6px;font-size:21px;letter-spacing:.5px}
  .sub{margin:0 0 20px;color:var(--dim);font-size:13px;word-break:break-all}
  .pick{display:block;width:100%;padding:20px;margin-bottom:12px;border:0;border-radius:16px;
    background:var(--accent);color:#fff;font-size:17px;font-weight:600;text-align:center;
    cursor:pointer;user-select:none}
  .pick.ghost{background:transparent;border:1.5px solid var(--line);color:var(--txt);font-weight:500}
  .pick:active{transform:scale(.985);opacity:.9}
  .pick small{display:block;font-weight:400;font-size:12px;opacity:.85;margin-top:3px}
  #status{margin:16px 0 6px;min-height:22px;font-size:14px;color:var(--dim)}
  #status.on{color:var(--accent)}
  #status.done{color:var(--ok)}
  #bar{height:4px;border-radius:2px;background:var(--line);overflow:hidden;margin-bottom:20px}
  #bar > i{display:block;height:100%;width:0;background:var(--accent);transition:width .25s}
  .grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:8px}
  .grid figure{margin:0;position:relative;aspect-ratio:1;border-radius:10px;overflow:hidden;background:var(--card)}
  .grid img{width:100%;height:100%;object-fit:cover;display:block}
  .grid figcaption{position:absolute;left:0;right:0;bottom:0;padding:3px 6px;font-size:10px;
    color:#fff;background:linear-gradient(transparent,rgba(0,0,0,.75));white-space:nowrap;
    overflow:hidden;text-overflow:ellipsis}
  .tips{margin-top:26px;padding:14px 16px;border:1px solid var(--line);border-radius:14px;
    color:var(--dim);font-size:13px}
  .tips b{color:var(--txt);font-weight:600}
  .tips li{margin:5px 0}
  ul.tips{padding-left:16px}
</style>
</head>
<body>
<h1>传照片到电脑</h1>
<p class="sub">__TITLE__</p>

<label class="pick">选择照片<small>可一次多选，原图上传不压缩</small>
  <input id="f" type="file" accept="image/*" multiple hidden>
</label>
<label class="pick ghost">现场拍一张<small>调后置相机</small>
  <input id="c" type="file" accept="image/*" capture="environment" hidden>
</label>

<div id="status"></div>
<div id="bar"><i></i></div>
<div class="grid" id="grid"></div>

<div class="tips">
  <b>拍摄建议</b>
  <ul>
    <li>门头要能看清店招文字</li>
    <li>包厢拍圆桌全景，带上麻将机</li>
    <li>菜品平视俯拍，别开美颜滤镜</li>
    <li>至少 6 张，横竖都行</li>
  </ul>
  <span id="hint"></span>
</div>

<script>
const statusEl = document.getElementById('status');
const barEl = document.querySelector('#bar > i');
const gridEl = document.getElementById('grid');
let total = 0, sent = 0;

function setStatus(text, cls){
  statusEl.textContent = text;
  statusEl.className = cls || '';
}
function setBar(){
  barEl.style.width = total ? (sent / total * 100).toFixed(1) + '%' : '0';
}
function addCard(name, url){
  const fig = document.createElement('figure');
  const img = document.createElement('img');
  img.src = url; img.alt = name;
  const cap = document.createElement('figcaption');
  cap.textContent = name;
  fig.append(img, cap);
  gridEl.prepend(fig);
}

async function send(file, idx){
  setStatus('上传中 ' + (idx + 1) + ' / ' + total + '：' + file.name, 'on');
  const url = '/up?name=' + encodeURIComponent(file.name);
  try{
    const r = await fetch(url, {method:'POST', body:file});
    const j = await r.json();
    if(j.ok){ addCard(j.name, '/thumb/' + encodeURIComponent(j.name)); }
    else{ setStatus('失败：' + (j.error || '未知错误'), ''); }
  }catch(e){
    setStatus('网络中断：' + e.message, '');
  }
  sent++; setBar();
}

async function handle(input){
  const files = Array.from(input.files || []);
  input.value = '';
  if(!files.length) return;
  total = files.length; sent = 0; setBar();
  for(let i = 0; i < files.length; i++){ await send(files[i], i); }
  setStatus('完成，共 ' + total + ' 张。电脑上可以直接开始处理了。', 'done');
}

document.getElementById('f').onchange = e => handle(e.target);
document.getElementById('c').onchange = e => handle(e.target);

// HEIC 是 iPhone 默认格式，电脑端拼图读不了，提前提示
(function(){
  const ua = navigator.userAgent;
  if(/iPhone|iPad/.test(ua)){
    document.getElementById('hint').innerHTML =
      '<br><b>iPhone 提示</b>：若上传后提示格式不支持，请到' +
      '「设置 → 相机 → 格式」选<b>「兼容性最佳」</b>，或直接截图后上传。';
  }
})();
</script>
</body>
</html>
"""


def make_handler(outdir, title):
    state = {"seq": 0, "files": []}
    lock = threading.Lock()

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass  # 静音，避免刷屏

        def _send(self, body, ctype, extra=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass

        def do_GET(self):
            p = urllib.parse.urlparse(self.path).path
            if p in ("/", "/index.html"):
                return self._send(PAGE.replace("__TITLE__", title),
                                  "text/html; charset=utf-8")

            if p == "/list":
                with lock:
                    return self._json({"files": state["files"]})

            if p.startswith("/thumb/"):
                name = os.path.basename(urllib.parse.unquote(p[7:]))
                fp = os.path.join(outdir, name)
                if not os.path.isfile(fp):
                    return self._send("not found", "text/plain")
                with open(fp, "rb") as f:
                    data = f.read()
                ext = os.path.splitext(name)[1].lower().lstrip(".")
                ctype = {"png": "image/png", "webp": "image/webp",
                         "gif": "image/gif", "bmp": "image/bmp"}.get(ext, "image/jpeg")
                return self._send(data, ctype)

            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            if u.path != "/up":
                return self._json({"ok": False, "error": "未知接口"}, 404)

            qs = urllib.parse.parse_qs(u.query)
            raw = (qs.get("name") or ["photo"])[0]

            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0:
                return self._json({"ok": False, "error": "空文件"})
            if n > MAX_BYTES:
                # 必须把请求体读掉，否则连接会错位
                self.rfile.read(n)
                return self._json({"ok": False, "error": "单张超过 60MB"})

            data = self.rfile.read(n)
            if len(data) != n:
                return self._json({"ok": False, "error": "传输不完整，请重试"})

            ext, is_heic = sniff(data)
            if is_heic:
                return self._json({
                    "ok": False,
                    "error": "HEIC 格式：iPhone 请在「设置→相机→格式」选兼容性最佳，或截图后上传",
                })
            if not ext:
                return self._json({"ok": False, "error": "不是可识别的图片格式"})

            with lock:
                state["seq"] += 1
                name = safe_name(raw, ext, state["seq"])
                fp = os.path.join(outdir, name)
                k = 1
                while os.path.exists(fp):
                    name = safe_name(raw, ext, state["seq"])[:-len(ext) - 1] + "_%d.%s" % (k, ext)
                    fp = os.path.join(outdir, name)
                    k += 1
                with open(fp, "wb") as f:
                    f.write(data)
                state["files"].append(name)

            print("  [收到] %-46s %6.1f KB" % (name, len(data) / 1024.0))
            return self._json({"ok": True, "name": name, "size": len(data)})

    return H


def main():
    ap = argparse.ArgumentParser(description="手机扫码传图到电脑")
    ap.add_argument("--dir", required=True, help="接收图片的目录（不存在会自动创建）")
    ap.add_argument("--port", type=int, default=0, help="端口（默认自动挑）")
    ap.add_argument("--minutes", type=int, default=30, help="服务存活分钟数（默认 30）")
    ap.add_argument("--title", default="", help="页面副标题")
    args = ap.parse_args()

    d = os.path.abspath(args.dir)
    os.makedirs(d, exist_ok=True)

    port = args.port or pick_port()
    ip = lan_ip()
    url = "http://%s:%d" % (ip, port)
    title = args.title or ("传到：%s" % d)

    banner("手机传图 | %s" % os.path.basename(d))
    print("落盘目录: %s" % d)
    print("已有图片: %d 张" % len([f for f in os.listdir(d)
                                  if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp"))]))

    if ip.startswith("127."):
        print("\n[!] 没拿到局域网 IP，可能没连 WiFi。手机将无法访问。")

    print("\n手机扫码地址:  %s" % url)
    qrp = os.path.join(d, "扫码传图.png")
    make_qr(url, qrp)          # 660px + 静区 4 模块，生成后自动打开，扫屏幕就行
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

    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(d, title))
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
