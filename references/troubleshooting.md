# 排障手册

按症状查，不按模块查。

## 图不对 / 全是别的店

这是最常遇到的问题，先分清是哪一种：

**症状 A：图完全跑偏，全是无关内容（风景、建筑、街景）**

原因：店名歧义，没有品类词约束。实测搜"一楼一饭店"会返回上海老洋房。

处理：
1. 确认跑过 `enrich.py`，看 `entity.json` 里的 `categories` 是否为空
2. 为空就手工指定：`enrich.py --store "店名" --category 火锅`
3. 重新 `fetch_images.py`，此时 query 会带上品类词

**症状 B：大部分对，混进几张同品类的其他店**

原因：搜索引擎只能保证品类对，不能保证是同一家。这是硬上限。

处理：复核阶段 `pick_images.py --exclude "编号"` 剔除。别指望自动化解决。

**症状 C：图够但风格杂乱，拼图违和**

原因：自动分配按分数排序，不管主题。

处理：写 `plan.json` 按主题分组（环境一组、菜品一组），传给 `build_note.py --plan`。

## 图带水印

`fetch_images.py` 已排除 nipic、摄图网、视觉中国等素材站域名。仍出现水印通常是：
- 微博/小红书用户的个人水印（`@某某`）→ URL 拦不住，复核时剔除
- 公众号转载图 → 同上

素材站图不要用，发出去有侵权风险，且平台会判低质。

## 全是菜品特写，没有门头和环境

已修复，但知道原理能帮你判断：脚本原来"凑够数量就停搜索"，前两个「店名+品类」词能出 60 多条，环境图排在后半段，而下载量只有 30 张，永远轮不到。

现在改成强制跑 4 个 query（覆盖菜品/门头/环境）并按 query 轮流取图。如果还是缺：

```bash
python scripts/fetch_images.py --store "店名" \
  --queries "店名 门店环境,店名 店内装修,店名 店门口" --count 12
```

小连锁/单店可能网上真的没几张环境图，那就用菜品 + 单张门头凑，别硬凑。

## 品类识别错了（把川菜判成西北菜）

已修复：词表补了"一店一菜"单品词（酸菜鱼/烤鸭/椰子鸡等），且只在标题提到店名的结果里统计品类。

仍判错时用 `--category` 直接指定，这是最快最稳的做法：

```bash
python scripts/enrich.py --store "店名" --out ./output --category 酸菜鱼
```

## 拼出来的封面有黑边

已修复：比例接近 3:4 的图完整呈现，差得远的直接裁切铺满。

若仍出现，检查源图是否极端比例（长图/全景），这种图本身不适合做封面，复核时剔除。

## 中文变方块 / 豆腐块

系统缺中文字体。

- Windows：确认 `C:/Windows/Fonts/msyh.ttc` 存在
- macOS：`/System/Library/Fonts/PingFang.ttc`
- Linux：`apt install fonts-noto-cjk`

也可用 `TANDIAN_FONT=/path/to/font.ttf` 指定。

## ModuleNotFoundError: No module named 'PIL'

WorkBuddy 环境里 `python` 是裸解释器，Pillow 装在另一个 venv。脚本已内置自愈（会打印"已自动切换"），正常情况不用管。

若仍报错，说明本机没有装了 Pillow 的解释器：

```bash
pip install pillow qrcode
```

然后用 `pip` 同目录的 python 执行，例如：
`C:/Users/<你>/.workbuddy/binaries/python/envs/default/Scripts/python.exe scripts/build_note.py ...`

## 手机扫码打不开

按顺序排查：

1. **地址是 172.x / 127.0.0.1** → 拿到了 Docker/WSL 虚拟网卡或本机回环。
   确认电脑连的是 WiFi 而不是纯有线/Docker 网络。脚本已排除 172.16~31 段，若仍异常，手动指定：
   `serve_to_phone.py --dir ... ` 后看输出地址，手动在手机输入 `http://<你的192.168地址>:<端口>`
2. **同一 WiFi 吗** → 手机连的是 4G 或另一个 WiFi 就连不上
3. **Windows 防火墙** → 首次运行会弹提示，选"允许访问"。已误点"取消"的话，去
   控制面板 → Windows Defender 防火墙 → 允许应用通过防火墙，找到 Python 勾上专用网络
4. **公司/酒店 WiFi 开了 AP 隔离** → 设备之间互相不可见，改用手机热点让电脑连上，或改用数据线/网盘

## 打包下载的 zip 打不开

zip 里是原始 JPEG，未压缩（`ZIP_STORED`），体积约等于图片总和。手机端用系统自带解压或"文件"App 打开。

## 服务跑完不收

`serve_to_phone.py` 默认 60 分钟后自动停。加 `--minutes 5` 缩短。或直接 Ctrl+C / 结束该后台任务。

## 自检总是不过

看输出的"硬伤"清单（`✗`），逐条对应 `references/copywriting.md` 末尾的"常见退回原因"表。

合规词（广告法/导流）命中必须改，不能带着发。

"建议优化"（`·`）里的项可以不改，不影响通过。

## 自检 100 分却显示未通过

不是 bug。有硬伤时分数不参与判定——比如正文一个 emoji 都没有，扣 4 分还剩 96，但这样的笔记发出去很平，所以直接判未通过。按"硬伤"改掉即可。

## 台账查重说撞车

`ledger.py check` 返回 2 时说明：
- 同店 30 天内写过 → 换角度（这次写菜品，上次写环境），或过阵子再发
- 标题相似度 ≥72% → 换句式
- 标签重合 ≥60% → 补几个新的细分标签

确实要重发时，跟用户确认后继续，`ledger.py add` 会记成新的一条。

## 想换输出目录

所有脚本都接受 `--out`（enrich/fetch）或 `--dir`（pick/build/check/serve/ledger add）。
目录结构固定为 `<out>/<日期>/<店名>/`，日期取运行当天，可用 `--out` 换根目录但日期由脚本决定。
