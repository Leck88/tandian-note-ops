#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""台账：记录写过的店，查重防同质化。

批量写店最怕的不是写不出来，是写出来彼此雷同 —— 同一家店重复发、
标题句式一样、标签撞车，平台会判定内容同质。这里把历史记在本地 SQLite，
每次开写前先查一遍。

查重四个维度：
  1. 同店重复   —— 同一家店 N 天内是否已写过（默认 30 天）
  2. 标题相似   —— 归一化后相似度 ≥ 0.72 视为撞车
  3. 标签重合   —— 重合率 ≥ 0.6 提醒换标签
  4. 开头撞车   —— 正文前 60 字相似度 ≥ 0.6

用法：
  python ledger.py check --store "某店" --title "港式复古火锅"
  python ledger.py add --dir ./output/2026-12-23/某店
  python ledger.py list --limit 20
  python ledger.py stats
"""

from common import *  # noqa: F401,F403

import re
import argparse
import datetime
import sqlite3
import difflib

ensure_runtime(["PIL"])

DEFAULT_DB = os.path.join(os.path.expanduser("~"), ".workbuddy",
                          "tandian-note-ledger.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  store TEXT NOT NULL,
  title TEXT,
  date TEXT,
  body_head TEXT,
  tags TEXT,
  n_img INTEGER DEFAULT 0,
  out_dir TEXT,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_store ON notes(store);
CREATE INDEX IF NOT EXISTS idx_date ON notes(date);
"""


def conn(db):
    ensure_dir(os.path.dirname(db))
    c = sqlite3.connect(db)
    c.executescript(SCHEMA)
    return c


def norm(s):
    """归一化：去掉空白、标点、emoji，用于相似度比较。"""
    s = re.sub(r"[\s\W_]+", "", (s or "").lower(), flags=re.UNICODE)
    return s


def ratio(a, b):
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def parse_note(path):
    if not os.path.isfile(path):
        return "", "", ""
    with open(path, encoding="utf-8") as f:
        raw = f.read().strip()
    lines = [l for l in raw.splitlines() if l.strip()]
    if not lines:
        return "", "", ""
    title = lines[0].lstrip("#").strip()
    tags = ""
    for l in reversed(lines):
        if l.strip().startswith("#"):
            tags = " ".join(re.findall(r"#[^\s#]+", l))
            break
    body = "\n".join(lines[1:]).strip()
    return title, body, tags


def cmd_check(args):
    c = conn(args.db)
    cur = c.cursor()

    # 1) 同店重复
    cur.execute("SELECT store, date, title, out_dir FROM notes ORDER BY id DESC")
    rows = cur.fetchall()

    same_store = []
    title_hits = []
    today = datetime.date.today()

    for store, date, title, out_dir in rows:
        if ratio(store, args.store) >= 0.9:
            try:
                d0 = datetime.date.fromisoformat(date)
                days = (today - d0).days
            except Exception:
                days = None
            same_store.append({"store": store, "date": date, "days_ago": days,
                               "title": title, "dir": out_dir})

        if args.title and title:
            r = ratio(title, args.title)
            if r >= 0.72:
                title_hits.append({"title": title, "date": date, "ratio": round(r, 2)})

    # 2) 标签重合
    tag_hits = []
    if args.tags:
        mine = set(re.findall(r"#?([^\s#]+)", args.tags))
        cur.execute("SELECT tags, title, date FROM notes WHERE tags IS NOT NULL")
        for tags, title, date in cur.fetchall():
            theirs = set(re.findall(r"#?([^\s#]+)", tags))
            if not theirs or not mine:
                continue
            ov = len(mine & theirs) / float(len(mine | theirs))
            if ov >= 0.6:
                tag_hits.append({"title": title, "date": date,
                                 "overlap": round(ov, 2)})

    # 3) 开头撞车
    head_hits = []
    if args.head:
        cur.execute("SELECT title, date, body_head FROM notes WHERE body_head IS NOT NULL")
        for title, date, bh in cur.fetchall():
            r = ratio(bh, args.head)
            if r >= 0.6:
                head_hits.append({"title": title, "date": date, "ratio": round(r, 2)})

    warn = []
    if same_store:
        recent = [s for s in same_store if s["days_ago"] is not None
                  and s["days_ago"] <= args.days]
        if recent:
            s = recent[0]
            warn.append("这家店 %d 天前写过（%s，标题《%s》），换个角度或过阵子再发"
                        % (s["days_ago"], s["date"], s["title"]))
    if title_hits:
        warn.append("标题与历史《%s》相似度 %.0f%%，换句式"
                    % (title_hits[0]["title"], title_hits[0]["ratio"] * 100))
    if tag_hits:
        warn.append("标签与《%s》重合 %.0f%%，补几个新的细分标签"
                    % (tag_hits[0]["title"], tag_hits[0]["overlap"] * 100))
    if head_hits:
        warn.append("正文开头与《%s》相似度 %.0f%%，换个切入点"
                    % (head_hits[0]["title"], head_hits[0]["ratio"] * 100))

    result = {
        "store": args.store,
        "ok": not warn,
        "warnings": warn,
        "same_store": same_store[:5],
        "similar_titles": title_hits[:5],
        "tag_overlap": tag_hits[:5],
        "head_overlap": head_hits[:5],
        "total_history": len(rows),
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        banner("查重 | %s" % args.store)
        print("历史记录 %d 条" % len(rows))
        if warn:
            print("\n[提醒]")
            for w in warn:
                print("  ! %s" % w)
        else:
            print("\n[通过] 没撞车，可以写")
        if same_store:
            print("\n这家店的历史：")
            for s in same_store[:5]:
                print("  · %s《%s》%s" % (s["date"], s["title"],
                                          "（%d 天前）" % s["days_ago"] if s["days_ago"] is not None else ""))
    return 0 if result["ok"] else 2


def cmd_add(args):
    d = os.path.abspath(args.dir)
    note = os.path.join(d, "note.txt")
    title, body, tags = parse_note(note)
    if not title:
        print("[错误] %s 里没有 note.txt 或标题为空" % d)
        return 1

    store = args.store or os.path.basename(d)
    manifest = read_json(os.path.join(d, "manifest.json"), {}) or {}
    n_img = len(manifest.get("outputs") or [])

    c = conn(args.db)
    c.execute(
        "INSERT INTO notes (store,title,date,body_head,tags,n_img,out_dir,created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (store, title, datetime.date.today().isoformat(),
         body[:60], tags, n_img, d,
         datetime.datetime.now().isoformat(timespec="seconds")))
    c.commit()
    print("[已记账] %s | 《%s》| %d 图 | %s" % (store, title, n_img, args.db))
    return 0


def cmd_list(args):
    c = conn(args.db)
    rows = c.execute(
        "SELECT date,store,title,n_img FROM notes ORDER BY id DESC LIMIT ?",
        (args.limit,)).fetchall()
    if not rows:
        print("台账为空")
        return 0
    print("%-12s %-22s %-30s %s" % ("日期", "店铺", "标题", "图数"))
    print("-" * 76)
    for date, store, title, n in rows:
        print("%-12s %-22s %-30s %s" % (date, (store or "")[:20], (title or "")[:28], n))
    return 0


def cmd_stats(args):
    c = conn(args.db)
    total = c.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    stores = c.execute("SELECT COUNT(DISTINCT store) FROM notes").fetchone()[0]
    print("台账 %s" % args.db)
    print("累计 %d 篇，覆盖 %d 家店" % (total, stores))
    rows = c.execute(
        "SELECT date, COUNT(*) FROM notes GROUP BY date ORDER BY date DESC LIMIT 7"
    ).fetchall()
    if rows:
        print("\n最近 7 天：")
        for date, n in rows:
            print("  %s  %d 篇" % (date, n))
    return 0


def main():
    ap = argparse.ArgumentParser(description="探店笔记台账 / 查重")
    ap.add_argument("--db", default=os.environ.get("TANDIAN_DB", DEFAULT_DB))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", help="写之前查重")
    p.add_argument("--store", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--tags", default="")
    p.add_argument("--head", default="", help="正文开头 60 字")
    p.add_argument("--days", type=int, default=30, help="同店重复的天数窗口")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("add", help="写完记账")
    p.add_argument("--dir", required=True)
    p.add_argument("--store", default="")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("list", help="看历史")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("stats", help="统计")
    p.set_defaults(func=cmd_stats)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
