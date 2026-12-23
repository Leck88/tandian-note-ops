#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""找图：按店名从多个免登录图源抓取实拍图，落地到 <out>/<date>/<店名>/raw/。

策略（自动降级）：
  源 1  Bing 图片     —— 主力，免登录，实测对"店名+商圈"命中携程/点评实拍图
  源 2  百度图片      —— 兜底补量（多为 500px 缩略图，会被 pick 环节降权）
  源 3  小红书 CDP    —— 可选增强，需本机 9222 端口已登录小红书
  源 4  本地目录导入  —— 用户自己给的图，优先级最高

设计要点：
  * 多 query 变体：店名 / 店名+商圈 / 店名+门头 / 店名+菜品 …… 避免单一词搜不到
  * 并发下载 + 三重校验（Content-Type、Pillow 可解码、最小宽度）
  * 全程只用标准库，Pillow 仅用于校验（缺了会自动换解释器，见 common.py）

用法：
  python fetch_images.py --store "一楼一饭店(徐家汇店)" --count 20
  python fetch_images.py --store "某店" --out ./output --xhs-port 9222
  python fetch_images.py --store "某店" --from-dir ./my_photos
"""

from common import *  # noqa: F401,F403  （必须第一行：触发解释器自愈）

import re
import html
import argparse
import urllib.parse
import urllib.request
import ssl
from concurrent.futures import ThreadPoolExecutor, as_completed

ensure_runtime(["PIL"])

from PIL import Image  # noqa: E402

ssl._create_default_https_context = ssl._create_unverified_context

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_BYTES = 12 * 1024 * 1024
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")

# 素材站/图库站域名黑名单：这些图带水印或版权限制，直接发出去有侵权风险。
# 命中即丢弃，不做下载。
WATERMARK_HOSTS = (
    "nipic", "699pic", "58pic", "588ku", "tukuppt", "pngtree", "zcool",
    "huaban", "duitang", "photophoto", "redocn", "16pic", "veer",
    "bigstock", "shutterstock", "istockphoto", "dreamstime", "alamy",
    "gettyimages", "stock.adobe", "fotolia", "vcg.com", "sucai",
    "mizhi", "aigei", "shejitu", "51yuansu", "chuangkit",
)


def is_stock_url(url):
    low = url.lower()
    return any(h in low for h in WATERMARK_HOSTS)


def http_get(url, referer=None, timeout=15):
    # 部分图片 URL 含中文/空格（如 CDN 的中文目录名），不转义会 UnicodeEncodeError
    url = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")
    hdr = {
        "User-Agent": UA,
        "Accept": "text/html,application/json,image/*,*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if referer:
        hdr["Referer"] = referer
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get("Content-Type", "")


# --------------------------------------------------------------------------
# query 变体
# --------------------------------------------------------------------------

def split_main(store):
    m = re.match(r"^(.+?)\s*[（(](.+?)[）)]\s*$", store)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return store.strip(), ""


def build_queries(store, entity=None, extra=None):
    """派生多角度搜索词。

    重要（实测）：**不要**把城市名或分店名拼进搜图词。
    "一楼一饭店 中关村店" 会让"中关村"抢走权重，搜回一堆街景商场；
    而 "一楼一饭店 火锅 港式茶餐厅"（店名+品类）能精准命中同一家店的实拍。
    所以这里只用：品类词组合 + 店名本体 + 少量场景词。
    """
    main, _branch = split_main(store)
    qs = []

    # 用户手写的词优先级最高：脚本按需提前停止，放后面等于永远轮不到
    if extra:
        qs += [e.strip() for e in extra if e.strip()]

    # 关键：一篇笔记需要"门头 + 环境 + 菜品"三类画面。
    # 脚本凑够候选就停，所以必须让三个维度各排一次，否则只能拿到一水儿的菜品特写。
    if entity and entity.get("best_query"):
        qs.append(entity["best_query"])

    cats = (entity or {}).get("categories") or []
    if cats:
        qs.append("%s %s" % (main, " ".join(cats[:1])))
        if len(cats) >= 2:
            qs.append("%s %s %s" % (main, cats[0], cats[1]))

    for suffix in ("门头", "环境", "店内", "招牌菜"):
        qs.append("%s %s" % (main, suffix))

    qs.append(main)
    seen, out = set(), []
    for q in qs:
        q = q.strip()
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out


# --------------------------------------------------------------------------
# 各图源
# --------------------------------------------------------------------------

def src_bing(query, first=1, count=35, timeout=15):
    """Bing 图片搜索。返回 [(url, source_tag), ...]"""
    url = ("https://cn.bing.com/images/async?q=%s&first=%d&count=%d&mkt=zh-CN&async=content"
           % (urllib.parse.quote(query), first, count))
    body, _ = http_get(url, referer="https://cn.bing.com/", timeout=timeout)
    text = html.unescape(body.decode("utf-8", "ignore"))
    urls = re.findall(r'"murl"\s*:\s*"([^"]+)"', text)
    return [(u, "bing") for u in urls]


def src_baidu(query, pn=0, rn=30, timeout=15):
    """百度图片 acjson 接口。多为缩略图，作为补量源。"""
    url = ("https://image.baidu.com/search/acjson?tn=resultjson_com&ipn=rj&word=%s&pn=%d&rn=%d"
           % (urllib.parse.quote(query), pn, rn))
    body, _ = http_get(url, referer="https://image.baidu.com/", timeout=timeout)
    try:
        data = json.loads(body.decode("utf-8", "ignore"))
    except Exception:
        return []
    out = []
    for item in data.get("data") or []:
        if not isinstance(item, dict):
            continue
        u = item.get("middleURL") or item.get("thumbURL") or item.get("hoverURL")
        if u:
            out.append((u, "baidu"))
    return out


def src_xhs_cdp(query, port=9222, count=12, timeout=20):
    """小红书（可选）：连本机已登录的 Chrome 调试端口，抓搜索结果里的图片直链。

    不模拟点击、不代发布，只读取公开搜索页里已渲染出来的 img src。
    失败一律返回空列表，由上层降级，不抛异常打断主流程。
    """
    try:
        import websocket  # noqa: F401
    except Exception:
        return []

    try:
        base = "http://127.0.0.1:%d/json/version" % port
        body, _ = http_get(base, timeout=5)
        ws_url = json.loads(body.decode("utf-8", "ignore")).get("webSocketDebuggerUrl")
        if not ws_url:
            return []
    except Exception:
        return []

    # 开一个新标签页走搜索
    try:
        import websocket
        target = "https://www.xiaohongshu.com/search_result?keyword=%s&type=51" % urllib.parse.quote(query)
        new_tab = "http://127.0.0.1:%d/json/new?%s" % (port, urllib.parse.quote(target, safe=""))
        req = urllib.request.Request(new_tab, method="PUT")
        with urllib.request.urlopen(req, timeout=8) as r:
            tab = json.loads(r.read().decode("utf-8", "ignore"))
        tab_ws = tab.get("webSocketDebuggerUrl")
    except Exception:
        return []

    urls = []
    try:
        import websocket
        ws = websocket.create_connection(tab_ws, timeout=timeout)
        ws.send(json.dumps({
            "id": 1, "method": "Runtime.evaluate",
            "params": {
                "expression": (
                    "(function(){var a=[].slice.call(document.querySelectorAll('img'));"
                    "return a.map(function(i){return i.currentSrc||i.src}).filter(Boolean)"
                    ".filter(function(s){return /xhscdn|sns-webpic/.test(s)}).slice(0,%d)})()"
                    % count
                ),
                "returnByValue": True,
            },
        }))
        # 等待页面加载
        import time
        time.sleep(4)
        ws.send(json.dumps({
            "id": 2, "method": "Runtime.evaluate",
            "params": {
                "expression": (
                    "(function(){var a=[].slice.call(document.querySelectorAll('img'));"
                    "return a.map(function(i){return i.currentSrc||i.src}).filter(Boolean)"
                    ".filter(function(s){return /xhscdn|sns-webpic/.test(s)}).slice(0,%d)})()"
                    % count
                ),
                "returnByValue": True,
            },
        }))
        deadline = timeout
        while deadline > 0:
            raw = ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == 2:
                vals = (msg.get("result", {}).get("result", {}) or {}).get("value") or []
                urls = list(vals)
                break
            deadline -= 1
        ws.close()
    except Exception:
        return []

    return [(u, "xhs") for u in urls]


# --------------------------------------------------------------------------
# 下载与校验
# --------------------------------------------------------------------------

def looks_image(data):
    if len(data) < 1024:
        return None
    head = data[:16]
    if head[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if head[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if head[:2] == b"BM":
        return ".bmp"
    return None


def download_one(job):
    """下载单张图并校验。返回 dict 或 None。"""
    url, tag, query, dest_dir, idx, min_width, timeout = job
    try:
        data, ctype = http_get(url, referer="https://cn.bing.com/", timeout=timeout)
    except Exception as e:
        return {"ok": False, "url": url, "err": "%s" % type(e).__name__}

    if len(data) > MAX_BYTES:
        return {"ok": False, "url": url, "err": "too_large"}
    if len(data) < 6 * 1024:
        return {"ok": False, "url": url, "err": "too_small"}

    ext = looks_image(data)
    if not ext and not ctype.startswith("image"):
        return {"ok": False, "url": url, "err": "not_image:%s" % ctype[:30]}

    tmp = os.path.join(dest_dir, "_tmp_%s_%04d" % (tag, idx))
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        with Image.open(tmp) as im:
            im.verify()
        with Image.open(tmp) as im:
            w, h = im.size
            fmt = (im.format or "JPEG").lower()
    except Exception as e:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return {"ok": False, "url": url, "err": "decode:%s" % type(e).__name__}

    if w < min_width:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return {"ok": False, "url": url, "err": "narrow:%dx%d" % (w, h)}

    if h > w * 2.6:
        ratio = "extreme_tall"
    else:
        ratio = "ok"

    name = "src_%s_%04d.%s" % (tag, idx, "jpg" if fmt in ("jpeg", "jpg") else fmt)
    final = os.path.join(dest_dir, name)
    os.replace(tmp, final)

    return {
        "ok": True, "url": url, "file": name, "source": tag, "query": query,
        "width": w, "height": h, "bytes": len(data), "ratio": ratio,
    }


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def import_local(src_dir, dest_dir, start=1):
    """把用户自己的图导进来（优先级最高，通常是本人实拍）。"""
    out, i = [], start
    if not src_dir or not os.path.isdir(src_dir):
        return out
    for fn in sorted(os.listdir(src_dir)):
        if not fn.lower().endswith(IMG_EXT):
            continue
        p = os.path.join(src_dir, fn)
        try:
            with Image.open(p) as im:
                w, h = im.size
                im.verify()
        except Exception:
            continue
        name = "src_own_%04d%s" % (i, os.path.splitext(fn)[1].lower())
        shutil.copy2(p, os.path.join(dest_dir, name))
        out.append({
            "ok": True, "url": "file://" + os.path.abspath(p), "file": name,
            "source": "own", "query": "(本地)", "width": w, "height": h,
            "bytes": os.path.getsize(p), "ratio": "ok",
        })
        i += 1
    return out


def interleave(cands):
    """按 query 轮流取一条，避免候选池被第一个 query 占满。

    实测教训：不轮流的话，前 68 条候选全是"店名+品类"搜来的菜品特写，
    而下载量只有 30 多张，排在后面的环境/门头图永远轮不到，成品只剩一水儿的菜。
    """
    buckets, order = {}, []
    for item in cands:
        q = item[2]
        if q not in buckets:
            buckets[q] = []
            order.append(q)
        buckets[q].append(item)

    out, alive = [], True
    while alive:
        alive = False
        for q in order:
            if buckets[q]:
                out.append(buckets[q].pop(0))
                alive = True
    return out


def main():
    ap = argparse.ArgumentParser(description="按店名抓取探店实拍图")
    ap.add_argument("--store", required=True, help="店名，可带分店括号")
    ap.add_argument("--out", default="./output", help="输出根目录")
    ap.add_argument("--count", type=int, default=20, help="目标图数（默认 20）")
    ap.add_argument("--min-width", type=int, default=640, help="最小宽度（默认 640）")
    ap.add_argument("--queries", default="", help="附加搜索词，逗号分隔")
    ap.add_argument("--from-dir", default="", help="本地图片目录（优先级最高）")
    ap.add_argument("--xhs-port", type=int, default=0, help="小红书 CDP 端口，如 9222")
    ap.add_argument("--no-baidu", action="store_true", help="跳过百度兜底源")
    ap.add_argument("--workers", type=int, default=12, help="并发下载线程数")
    ap.add_argument("--timeout", type=int, default=10)
    args = ap.parse_args()

    d = store_dir(args.out, args.store)
    raw = ensure_dir(os.path.join(d, "raw"))
    # 只清理上次中断留下的临时文件。
    # 不清空已有图：每家店是独立目录不会串味，重跑累积更多候选反而更有利，
    # 也避免触发环境的批量删除保护。
    for fn in os.listdir(raw):
        if fn.startswith("_tmp_"):
            try:
                os.remove(os.path.join(raw, fn))
            except Exception:
                pass

    banner("找图 | %s" % args.store)
    collected = []   # [(url, tag, query)]

    own = import_local(args.from_dir, raw)
    print("[own  ] 本地导入 %d 张" % len(own))
    collected_meta = list(own)

    # 候选池：先查完所有源再统一下载，避免重复下载同一 URL
    seen_urls = set()
    candidates = []

    stock_dropped = [0]

    def push(pairs, query):
        for u, tag in pairs:
            if is_stock_url(u):
                stock_dropped[0] += 1
                continue
            key = re.sub(r"^https?://", "", u).split("?")[0].lower()
            if key in seen_urls:
                continue
            seen_urls.add(key)
            candidates.append((u, tag, query))

    queries = build_queries(
        args.store,
        read_json(os.path.join(d, "entity.json"), None),
        args.queries.split(",") if args.queries else None,
    )
    ent = read_json(os.path.join(d, "entity.json"), None)
    if ent:
        print("[实体] 品类: %s" % ("、".join(ent.get("categories") or []) or "(未识别)"))
        print("[实体] 完整名: %s" % (ent.get("full_name") or args.store))
    else:
        print("[实体] 无 entity.json，建议先跑 enrich.py 提高命中率")
    print("[query] %s" % " | ".join(queries[:6]))

    # 每个 Bing query 返回约 35 条。但"凑够就停"会让环境/门头类词永远轮不到，
    # 结果是一整套笔记全是菜品特写。所以强制至少跑 4 个 query（覆盖菜品/门头/环境）。
    need = max(args.count * 2, 40)
    min_queries = min(len(queries), 4)
    for i, q in enumerate(queries):
        if i >= min_queries and len(candidates) >= need:
            break
        try:
            got = src_bing(q, first=1, count=35, timeout=args.timeout)
            print("[bing  ] %-28s +%d" % (q[:28], len(got)))
            push(got, q)
        except Exception as e:
            print("[bing  ] %-28s 失败 %s" % (q[:28], type(e).__name__))

    if not args.no_baidu and len(candidates) < need:
        for q in queries[:3]:
            try:
                got = src_baidu(q, timeout=args.timeout)
                print("[baidu ] %-28s +%d" % (q[:28], len(got)))
                push(got, q)
            except Exception as e:
                print("[baidu ] %-28s 失败 %s" % (q[:28], type(e).__name__))

    if args.xhs_port:
        try:
            got = src_xhs_cdp(args.store, port=args.xhs_port)
            print("[xhs   ] CDP 端口 %d +%d" % (args.xhs_port, len(got)))
            push(got, args.store)
        except Exception as e:
            print("[xhs   ] 失败 %s" % type(e).__name__)

    print("\n[pool  ] 去重后候选 %d 条，开始并发下载…" % len(candidates))

    jobs = []
    for i, (u, tag, q) in enumerate(interleave(candidates), 1):
        if i > args.count * 4:
            break
        jobs.append((u, tag, q, raw, i, args.min_width, args.timeout))

    results, fails = [], {}
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(download_one, j) for j in jobs]
        for f in as_completed(futs):
            r = f.result()
            if r.get("ok"):
                results.append(r)
            else:
                err = (r.get("err") or "?").split(":")[0]
                fails[err] = fails.get(err, 0) + 1

    all_meta = collected_meta + results
    # 按宽度降序，宽图优先
    all_meta.sort(key=lambda x: (-(x.get("width") or 0), -(x.get("bytes") or 0)))

    write_json(os.path.join(d, "sources.json"), {
        "store": args.store,
        "date": __import__("datetime").date.today().isoformat(),
        "queries": queries,
        "total": len(all_meta),
        "items": all_meta,
    })

    by_src = {}
    for m in all_meta:
        by_src[m["source"]] = by_src.get(m["source"], 0) + 1

    print("\n[下载  ] 成功 %d 张  %s" % (len(all_meta), by_src))
    if fails:
        print("[丢弃  ] %s" % fails)
    if stock_dropped[0]:
        print("[水印图] 已排除素材站图 %d 条（nipic/摄图网等，带水印不可直接用）"
              % stock_dropped[0])
    print("[目录  ] %s" % raw)

    if len(all_meta) < 6:
        print("\n[!] 图不足 6 张。建议：")
        print("    · 加参数 --queries \"店名,菜品名\" 补充搜索词")
        print("    · 用自己的实拍图：--from-dir <目录>")
        print("    · 换更宽的商圈词再跑一次")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
