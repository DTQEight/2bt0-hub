# 2bt0 资源库

从 [2bt0.com](https://www.2bt0.com) 同步影片列表、详情和海报，磁力链接统一从 115transfer 论坛库匹配并落库到本地 SQLite，提供 Web 界面浏览、检索与追新。

该站是 Vue 单页应用，直接抓页面只能拿到空壳，因此本项目直连其后端 JSON API（`/prod/api/v1/*`），匿名访问、无需登录。

当前库内约 **82 万条**磁力（电影 2.2 万页、电视剧 1.9 万页）。

## 功能

- **双板块抓取**：电影、电视剧分开抓取、分开浏览（站点热门榜 3/4/5 不抓）
- **三种同步模式**：断点续抓、增量更新（秒级追新）、全量重抓
- **三个列表 Tab 都读本地库**：电影 / 电视剧 Tab 是各自板块的片名海报墙（每页 24 部，可按最新入库/评分最高/评分人数/上映时间/版本数排序）；「本地磁力库」是全部板块的全部磁力版本列表，可切电影 / 电视剧 / 全部；搜索均匹配片名、原名、别名、演员、导演、种子名与 info_hash
- **筛选条**：分类参考主站影片库（影视类型 / 制片地区 / 上映年份 / 资源画质 / 影视标签 五组标签 + 排序方式 + 高级筛选：评分人数、豆瓣评分区间、仅看 IMDb），站点那项「仅显示网盘资源」不做；可选项由本地库实际数据聚合，点了一定有结果
- **影片详情卡**：点开某部影片后置顶展示，布局参考主站详情页（250×375 海报 + 片名年份 + 原名/别名 + 导演/编剧/主演/类型/地区/语言/上映日期/片长 + 豆瓣与 IMDb 评分胶囊外链 + 剧情简介限高滚动）；导演/编剧/主演的**姓名可点**，点了回到海报墙只看这个人的作品
- **影片详情页画质筛选**：这部片子的磁力按画质分桶（HDTV / WEB-1080P / WEB-4K / 1080P蓝光 / 1080P-Remux / 4K蓝光 / 4K蓝光原盘 / 蓝光原盘 / 3D / 杜比视界 / 720P / 标清 / 枪版 / 其他），点胶囊只看该画质，标签带条数、空桶自动隐藏；规则见 `app/quality.py`，只对这部影片的种子按需计算、不落库。注意它与筛选条里的「资源画质」不是一回事：那个来自影片详情字段（Blu-ray 这种介质标记），这个是从**种子标题**里解析出的发布规格（`BluRay.REMUX.1080p`）
- **影片资料**：片名、原名、别名、年份、上映日期、类型、地区、语言、片长、豆瓣/IMDB 评分、导演、编剧、主演、剧情简介
- **海报本地化**：拉影片详情时把图床海报下载到 `DATA_DIR/posters`，由 `/posters/{文件名}` 提供，图床限流或下线也不影响浏览；扩展名按图片真实字节判断（图床会把 WebP 当 `image/png` 返回）
- **每日定时增量**：到点自动对电影、电视剧依次追新，跟进新片详情（海报/评分），再从 115 论坛库匹配电影磁力；开关与时间可在网页修改
- **企业微信汇总**：每轮任务结束后发送一条汇总，包含新增资源、详情成功/失败、海报缺失和 115 磁力匹配结果
- **对外 API（供其他应用接入）**：查询类 `/api/*` 使用 `X-API-Key`；同步、日志、115 转存等控制类接口需要后台登录。密钥在「同步」页底部可查，接入示例见下文「其他应用接入」
- **手动备份**：需要还原点时用 `VACUUM INTO` 生成紧凑快照（保留最近 7 份），不做每日自动备份（每日新增仅 1~2 MB，一份快照却有 640 MB）
- **终端风格日志页**：5 秒自动刷新、自动滚底、ERROR/WARNING 着色
- **深色主题**：顶部 5 个 Tab（电影 / 电视剧 / 本地磁力库 / 日志 / 同步），列表数据全部来自本地库，不再在线浏览站点列表
- **手机适配**：≤720px 顶栏自动分两行、Tab 条横向滑动、同步徽标独占一行；海报墙固定两列；按钮与输入框按触控尺寸放大，输入框字号 ≥16px 避免 iOS 聚焦时整页缩放

## 快速开始

### NAS 部署（拉取已构建镜像，无需本地构建）

```bash
# 1. 把 docker-compose.nas.yml 放到 NAS 上任意目录
# 2. cd 到该目录执行：
docker compose -f docker-compose.nas.yml up -d
# 3. 浏览器打开 http://<NAS的IP>:8000
```

镜像公开，无需 `docker login`；支持 `linux/amd64` 与 `linux/arm64`。

> 电影磁力改从 115transfer 的论坛监控库匹配（2bt0 匿名已取不到磁力）：
> `docker-compose.nas.yml` 默认把 `/volume6/docker/115transfer/data` 只读挂到
> 容器 `/forum`，路径不同时改环境变量 `FORUM_DATA_DIR`。没有这个库时，
> 论坛里匹配不到的电影会被跳过。电视剧暂不调用主站磁力接口，仍会同步
> 列表里的影片 ID、主站详情页和海报，磁力链接保持为空。

### 本地构建

```bash
docker compose up -d --build
# 打开 http://127.0.0.1:8001
```

### 首次使用

1. 进「同步」页，点电影的「开始全量同步」，等抓完（约 3~8 小时，视站点速度）；抓完会自动接着拉该板块的影片详情（海报/评分）
2. 电影跑完再点电视剧；电视剧只同步列表和详情，磁力接口暂留空
3. 之后每天定时增量会自动追新并跟进新片详情，也可手动点「增量更新」

## 目录结构

```
app/
  main.py           FastAPI 入口与全部 API 路由
  db.py             SQLite 数据层（建表、去重写入、查询、备份）
  sync.py           全量同步 / 增量更新 / 断点续抓
  movies.py         影片详情批量拉取（4 线程后台任务）+ 顺手本地化海报
  posters.py        海报本地化（图床下载 → DATA_DIR/posters）
  quality.py        种子画质分桶（BluRay.Remux.1080p → 「1080P-Remux」等标签）
  scheduler.py      每日定时增量 + 手动数据库备份
  forum_db.py       115transfer 论坛库导入与电影磁力匹配
  resource_refs     主站资源引用表（db.py 内，允许磁力为空）
  sources/
    base.py         数据源抽象（Item / PageResult / Source）
    bt0.py          2bt0 数据源（getTList / getVideoDetail 等接口）
    local.py        本地库数据源（查自己）
  static/           前端（原生 JS，无框架）
  Dockerfile
```

## 数据存储

数据库位于 `DATA_DIR/db/magnets.db`，SQLite 开启 WAL 模式（读写并发）。

### `resource_refs` — 主站资源引用表

保存主站列表里的板块、种子 ID、影片 ID、发布名、详情页、大小和发布时间。磁力可以
暂时为空，详情同步和 115 磁力匹配分别处理；首次启动会从历史 `magnets` 自动回填。

### `magnets` — 种子表

以 `info_hash`（种子 info 字典的 SHA-1）为唯一键去重。重复抓到时只刷新 `last_seen_at`，并补齐原来为空的字段，不覆盖已有内容。

| 列 | 说明 |
|---|---|
| `info_hash` | 种子指纹（唯一键） |
| `magnet` | 磁力链接 |
| `title` | 资源完整发布名（含画质/字幕/压制组） |
| `size` | 文件大小 |
| `published_at` | 发布日期（站点的「9小时前」等相对时间已换算成真实日期） |
| `category` | 所属板块（电影 / 电视剧） |
| `detail_url` | 站点详情页地址 |
| `source` | 数据来源；新论坛磁力记为 `115transfer`，历史主站磁力保留 `bt0` |
| `torrent_name` | 种子文件名（按需解析 `.torrent` 时才有） |
| `trackers` | Tracker 列表（JSON） |
| `first_seen_at` | 首次入库时间 |
| `last_seen_at` | 最近一次见到的时间 |
| `movie_id` | 关联影片表（`movies.idcode`） |
| `movie_title` | 片名 |

### `movies` — 影片表

影片级元数据按 `idcode` 唯一。一部影片平均对应十余个种子版本，长文本（简介、主演）只存一份。

`idcode`（即豆瓣 subject id，可拼 `movie.douban.com/subject/{idcode}/`）、`title`、`otitle`、`alias`、`years`、`category`（类型）、`area`、`language`、`episodes`、`long_time`、`doub_score`、`doub_votes`（评价人数）、`imdb_id`、`imdb_score`、`imdb_votes`、`image`（图床海报 URL）、`director`、`performer`、`abstract`、`tags`（影视标签，逗号分隔）、`definition`（画质，逗号分隔）、`release`（上映日期**原文**，多地区逗号分隔、顺序不固定，如 `2008-10-09(中国大陆),2008-06-27(美国)`，站点仅电影有；详情卡取含「中国大陆」那段显示、没有则取首段标「首映」）、`writer`（编剧，站点字段 `edit`）、`video_type`（站点板块标记 1=电影 2=电视剧）、`site_updated_at`（站点侧影片更新时间，区别于本库的 `fetched_at`）、`poster_path`（本地海报文件名）、`detail_ver`（详情版本）、`fetched_at`

`tags` / `definition` 是筛选条用的两个字段（详情接口里就有，之前没存）。加进来时把 `detail_ver` 一并加上：版本低于当前的旧记录会计入「待拉取」，重拉一次补齐，否则老片永远筛不出标签和画质。加 `release` / `writer` / `video_type` / `site_updated_at` 与海报本地化时再把版本升到 2，同样会整体重拉一遍。

### 海报缓存

`DATA_DIR/posters/{idcode}.{ext}`：拉影片详情时从图床下载一份，扩展名按图片真实字节判定（`.jpg` / `.webp` / `.png` / `.gif` / `.avif`，实测图床会把 WebP 当 `image/png` 返回）。接口返回的 `image` 命中本地缓存时是 `/posters/{文件名}`，未缓存或文件已被删则回落到图床原地址。约 9.4 万部影片全缓存下来 6~7GB，一般按需拉取即可。

### 其他表

- `resource_refs` — 主站资源引用，允许没有磁力，是详情同步和 115 匹配的桥梁
- `movie_people` — 演职人员（`movie_id` / `role` 演员·导演·编剧 / `ord` 站点主创顺序 / `name`）。从 `movies` 的三条逗号串拆出来，用于「点人名看他的全部作品」与按人名精确筛选（整串存法只能 LIKE 子串匹配，搜"白"会命中"白石晴香"）；建表后首次启动会用库里现有字段自动回填，之后随详情入库一起更新
- `sync_state` — 同步进度（`bt0:1` = 电影已抓页码；`bt0:1:done` = 已完成全量）
- `settings` — 网页可改的配置（定时任务开关与小时）

## 同步模式

| 模式 | 触发方式 | 行为 |
|---|---|---|
| 断点续抓 | 容器启动检测到断点会自动开始 | 从上次完成页 +1 开始，直到抓完 |
| 增量更新 | 同步页「增量更新」按钮 / 每日定时 | 只扫前 10 页，连续 10 页无新资源即停（约 20 秒） |
| 全量重抓 | 同步页「开始全量同步」按钮 | 从第 1 页抓到末尾，用于首次建库或重建字段 |

说明：

- 增量更新要求该板块已完成全量同步，否则后端返回 409
- 4 线程并发抓取；同板块一页 20 条，一批写入
- 站点 API 的 `total` 字段不可信（恒为 400），页数由「连续空页 + 多级探测」判定
- 站点开启了 WAF 校验，但**不需要人工拖滑块**：站点返回的是 JS 挑战页（`ge_js_validator_18` token），程序会自动解析并重试；该 token 与请求 IP 绑定，所以从浏览器复制的 Cookie 在 NAS/容器里通常直接失效。处理：在网页「同步」页点「自动获取」（容器内直接换取带当前出口 IP 的 Cookie 并落库），也可手动粘贴 Cookie，均**立即生效、无需重启**；`BT0_COOKIE` 环境变量仅作兜底（网页设置优先）。断点不受影响
- 顶部呼吸灯与「同步」页实时显示板块、页码、库内条数、速度与 ETA
- 影片详情按板块并入电影/电视剧卡片：各自显示「已入库 / 待拉取」与独立进度条、速度、ETA 和「拉取详情」按钮；板块同步（全量/续抓/增量）跑完自动跟进本板块详情，详情跑完也会显示在顶栏呼吸灯上
- 详情字段加了 `tags` / `definition` 之后，之前入库的影片算「待拉取」，需要在同步页点一次「拉取详情」重拉补齐（筛选条要靠这两个字段筛标签和画质）
- 同步在服务端后台运行，关掉浏览器不受影响；重建容器也不丢进度
- 浏览器后退/前进在应用内导航：进影片详情、切 Tab、翻页、搜索、筛选都会记入历史，按「返回」回到上一个视图而不是离开站点；耗尽应用内历史后再按返回才离开
- 启动时若有多个板块存在断点，会依次自动续抓（电影跑完接着跑电视剧）；手动停止其中一个板块后，剩余板块不再自动启动
- 数据库备份是手动的：改表结构、重抓全量之前跑一次即可（`docker exec resource-hub python -c "import scheduler; scheduler.backup_database()"`）。快照按 `backups/magnets-YYYYMMDD.db` 命名，同一天重复跑会覆盖，只保留最近 7 份

## 部署注意

- **必须单 worker 运行**（默认即如此）：应用启动时会拉起后台线程做断点续抓、每日定时增量与详情拉取，给 uvicorn 加 `--workers N` 会得到 N 份互相冲突的后台任务并重复请求站点

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DATA_DIR` | `/data` | 数据库、日志、备份、海报缓存的存放目录 |
| `TZ` | 容器默认（UTC） | 时区，定时任务按此触发，务必设为 `Asia/Shanghai` |
| `SYNC_HOURS` | `0,6,12,18` | 每日增量触发时刻（逗号分隔）；网页改过之后以数据库为准，兼容旧 `SYNC_HOUR` |
| `BT0_COOKIE` | 空 | 2bt0 站点 WAF 校验 Cookie（`ge_js_validator_18=xxx`）的环境变量兜底，一般**留空**：程序会自动从站点 JS 挑战页换取，也可在网页「同步」页点「自动获取」或手动粘贴（存数据库，立即生效、无需重启）。环境变量只在网页未设置时生效 |

## API

查询类 `/api/*` 需要 API 密钥；同步、日志、115、企微等控制类接口需要后台登录
Cookie。`/api/health`、`/api/apikey`、`/api/docs`、`/api/openapi.json` 豁免 API 密钥。
调用方在请求头带 `X-API-Key: <密钥>`；网页端由前端自动补上，无需手动填。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查（无需密钥，容器 healthcheck 用它） |
| GET | `/api/items` | 抓取/浏览条目（`source`、`sc`、`q`、`page`、`category`、`movie_id`、`quality`） |
| GET | `/api/groups` | 本地库按片名分组（海报墙）：`q`、`person`（人名精确筛选）、`category`、`sort`、`page`；筛选 `ftype`/`farea`/`fyears`/`fquality`/`ftag`/`votes_min`/`score_min`/`score_max`/`imdb_only` |
| GET | `/api/filters` | 筛选条可选项（`category` 可选）：只返回本地库确实有数据的标签 |
| GET | `/api/movie/{idcode}` | 影片详情 |
| GET | `/api/movie/{idcode}/versions/qualities` | 该影片各画质桶的版本数（详情页磁力筛选条；只返回有货的桶） |
| GET | `/api/magnets` | 取磁力：按 `movie_id` 或 `info_hash`，可带 `quality`、`limit`、`offset`、`format`，详见下节 |
| GET | `/api/apikey` | 查看密钥（无需密钥，但**仅局域网/本机**可读） |
| GET / POST | `/api/bt0cookie` | 2bt0 WAF 验证 Cookie：GET 掩码展示当前生效值与来源，POST 保存（存 settings 表）并立即生效，无需重启 |
| POST | `/api/bt0cookie/renew` | 在容器内自动获取新的 WAF Cookie（清空旧值请求站点、从 JS 挑战页取带当前出口 IP 的 token，验证通过后落库；失败回滚） |
| POST | `/api/bt0cookie/test` | 用当前（或传入的）Cookie 真实请求一次列表接口，返回条数/耗时/样例 |
| GET | `/posters/{文件名}` | 本地缓存的海报图（不在 `/api` 下，无需密钥；未缓存返回 404，前端回落图床） |
| POST | `/api/sync/start` | 启动同步（`section`、`mode`、`start_page`、`workers`） |
| GET | `/api/sync/status` | 同步状态（进度、速度、ETA） |
| POST | `/api/sync/stop` | 停止同步 |
| POST | `/api/movies/start` | 启动影片详情批量拉取（`section` 可选，不传则拉全部板块） |
| GET | `/api/movies/status` | 影片拉取状态 |
| POST | `/api/movies/stop` | 停止影片拉取 |
| GET / POST | `/api/schedule` | 读取 / 修改每日定时增量配置 |
| GET | `/api/logs` | 读取日志尾部（`lines`） |
| POST | `/api/115/transfer` | 转存磁力到 115（`magnet` / `info_hash` / `movie_id` 三选一） |

其余 `/api/115/*` 接口见 `/api/docs`。

接口文档：`/api/docs`（Swagger UI）。注意「Try it out」不会自动带密钥，调试请用下面的 curl 示例。

## 其他应用接入

**查询密钥不等于后台权限**：`X-API-Key` 用于影片、磁力等查询接口；启停同步、
改定时任务、115 转存等控制接口还需要后台登录 Cookie。所以：
- 只发给可信的应用/脚本，不要贴进公开仓库或前端网页源码；
- 服务一旦暴露到公网，持钥匙者可批量读取查询数据，但不能操作后台；建议保持只在局域网内使用（或配合反向代理再加一层认证）。

密钥从哪来（三种方式，同一个值）：
1. 网页「同步」页最底部「对外 API」卡片，可一键复制；
2. `GET /api/apikey`（仅局域网/本机可读，公网访问返回 403）；
3. 容器首次启动时日志里打印一次：`docker logs resource-hub | grep "API 密钥"`。

> 网页端靠 `/api/apikey` 自动取密钥，所以**网页只适合在局域网/本机打开**。
> 若哪天把服务挂到公网反向代理后面，`/api/apikey` 会 403，网页将无法加载数据
> （API 本身仍可用，脚本带密钥即可）。

### 取磁力（最常用）

```bash
KEY=<你的密钥>

# 取某部影片的全部磁力（JSON，带画质标签）
curl -H "X-API-Key: $KEY" "http://<host>:8000/api/magnets?movie_id=36934908"

# 只要 1080P 蓝光的，且直接输出磁力链接纯文本（一行一条，便于管道给下载器）
curl -H "X-API-Key: $KEY" \
  "http://<host>:8000/api/magnets?movie_id=36934908&quality=1080P蓝光&format=magnets" \
  > links.txt

# 按 info_hash 取单条
curl -H "X-API-Key: $KEY" "http://<host>:8000/api/magnets?info_hash=<40位hash>"
```

参数：

| 参数 | 说明 |
|---|---|
| `movie_id` / `info_hash` | 二选一（都传时以 `info_hash` 为准）；前者取整片版本，后者取单条 |
| `quality` | 只取某画质桶：`3D`/`杜比视界`/`4K蓝光原盘`/`蓝光原盘`/`4K-Remux`/`1080P-Remux`/`4K蓝光`/`1080P蓝光`/`WEB-4K`/`WEB-1080P`/`HDTV`/`1080P`/`720P`/`标清`/`枪版`/`其他`；非法值返回 400 并列出可选值 |
| `limit` / `offset` | 分页，默认 200 / 0，`limit` 上限 1000 |
| `format` | `json`（默认，带 info_hash/大小/日期/画质等元数据）、`text`（纯文本带一行注释头）、`magnets`（纯磁力链接，一行一条） |

`format=text|magnets` 时返回 `text/plain`，总数在响应头 `X-Total-Count` / `X-Returned-Count` 里。
密钥也可用 `?key=<密钥>` 传（方便浏览器直接点开验证），但会留在访问日志，正式集成建议用请求头。

### 搜索 / 元数据

```bash
# 按片名搜索影片（海报墙同款分组结果：片名、年份、评分、版本数、海报地址）
curl -H "X-API-Key: $KEY" "http://<host>:8000/api/groups?q=因果报应&category=电影"
#   → {"groups":[{"movie_id":"36934908","title":"因果报应","years":"2024",
#                 "doub_score":"8.4","versions":19,"image":"/posters/..."}], ...}

# 影片完整元数据（原名/别名/导演/主演/地区/语言/上映/豆瓣 IMDb/简介…）
curl -H "X-API-Key: $KEY" "http://<host>:8000/api/movie/36934908"

# 该片有哪些画质、各有几个版本（先看再决定筛哪个）
curl -H "X-API-Key: $KEY" "http://<host>:8000/api/movie/36934908/versions/qualities"
#   → {"qualities":[{"name":"WEB-4K","count":12},{"name":"WEB-1080P","count":7}],"total":19}

# 分页浏览本地库（source=local），或用 ?q= 关键词搜种子名/hash
curl -H "X-API-Key: $KEY" "http://<host>:8000/api/items?source=local&page=1&q=Maharaja"
```

`image` / 海报字段本地命中时是 `/posters/xxx.webp`（拼接主机地址即可），未缓存时是图床外链。

### 控制同步与 115 转存

```bash
# 触发电视剧增量更新（要求该板块已完成全量同步）
curl -X POST -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"section":2,"mode":"update"}' "http://<host>:8000/api/sync/start"

# 查询同步进度（running/板块/页码/速度/ETA）
curl -H "X-API-Key: $KEY" "http://<host>:8000/api/sync/status"

# 把某部影片的全部版本转存到 115（目标目录取「115 转存」页里选定的默认目录）
curl -X POST -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"movie_id":"36934908"}' "http://<host>:8000/api/115/transfer"
```

`POST` 接口都要求 `Content-Type: application/json`。

## 说明

本项目仅做资源索引与元数据聚合，不存储、不转发任何文件内容。请遵守当地法律法规，仅将抓取结果用于个人学习与研究。
