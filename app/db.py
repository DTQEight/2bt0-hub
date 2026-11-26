"""磁力链接本地数据库（SQLite）。

存储位置：DATA_DIR/db/magnets.db（docker 部署时落在宿主机 data/db/ 目录）。

写入来源（全部按 info_hash 去重，重复时保留更完整的字段）：
- /api/items 浏览时：各数据源返回的磁力条目
- /api/magnet 按需解析：种子文件解析出的磁力
- 后台全量同步（sync.py）：2bt0 全部分页
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import quality

logger = logging.getLogger("resource-hub.db")

_LOCK = threading.Lock()  # 序列化写事务


def _db_path() -> Path:
    data_dir = Path(os.getenv("DATA_DIR", "/data")).resolve()
    db_dir = data_dir / "db"
    db_dir.mkdir(parents=True, exist_ok=True)
    return db_dir / "magnets.db"


@contextmanager
def _db():
    conn = sqlite3.connect(_db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")  # 允许读写并发
        with conn:  # 事务：异常时回滚
            yield conn
    finally:
        conn.close()


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS magnets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    info_hash TEXT NOT NULL UNIQUE,
    magnet TEXT NOT NULL,
    title TEXT DEFAULT '',
    size TEXT DEFAULT '',
    published_at TEXT DEFAULT '',
    category TEXT DEFAULT '',
    detail_url TEXT DEFAULT '',
    source TEXT DEFAULT '',
    torrent_name TEXT DEFAULT '',
    trackers TEXT DEFAULT '',
    movie_id TEXT DEFAULT '',
    movie_title TEXT DEFAULT '',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
-- 影片表：站点 getVideoDetail 接口的影片维度元数据，按 idcode 唯一。
-- 一部影片对应多条种子（magnets.movie_id），故影片级字段不重复存在种子上。
CREATE TABLE IF NOT EXISTS movies (
    idcode TEXT PRIMARY KEY,
    title TEXT DEFAULT '',
    otitle TEXT DEFAULT '',
    alias TEXT DEFAULT '',
    years TEXT DEFAULT '',
    category TEXT DEFAULT '',
    area TEXT DEFAULT '',
    language TEXT DEFAULT '',
    episodes TEXT DEFAULT '',
    long_time TEXT DEFAULT '',
    doub_score TEXT DEFAULT '',
    doub_votes TEXT DEFAULT '',
    imdb_id TEXT DEFAULT '',
    imdb_score TEXT DEFAULT '',
    imdb_votes TEXT DEFAULT '',
    image TEXT DEFAULT '',
    director TEXT DEFAULT '',
    performer TEXT DEFAULT '',
    abstract TEXT DEFAULT '',
    tags TEXT DEFAULT '',
    definition TEXT DEFAULT '',
    release TEXT DEFAULT '',
    writer TEXT DEFAULT '',
    site_updated_at TEXT DEFAULT '',
    video_type TEXT DEFAULT '',
    poster_path TEXT DEFAULT '',
    detail_ver INTEGER DEFAULT 0,
    fetched_at TEXT NOT NULL
);
-- 演职人员：把 movies 的 performer/director/writer 三条逗号串拆成独立记录。
-- 整串存法只能做 LIKE 子串匹配（搜"白"会命中"白石晴香"），拆开后才能
-- 「点某个演员看他的全部作品」并按人名精确筛选；ord 保留站点给的主创顺序。
CREATE TABLE IF NOT EXISTS movie_people (
    movie_id TEXT NOT NULL,
    role TEXT NOT NULL,
    ord INTEGER NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (movie_id, role, name)
);
-- 论坛磁力索引：115transfer 容器监控的论坛帖（forum_monitor.db）导入而来。
-- 2bt0 站点 2026-11 中旬起对未登录请求拒绝返回磁力，电影磁力改从这里按
-- 「发布名前缀」匹配（帖子标题 = 2bt0 发布名 + 空格 + 体积）。
-- norm 是发布名归一化结果（论坛把方括号里的「+」写成「/」），带 NOCASE
-- 索引，供 LIKE '前缀%' 走索引定位。
CREATE TABLE IF NOT EXISTS forum_magnets (
    tid INTEGER NOT NULL,
    magnet TEXT NOT NULL,
    title TEXT DEFAULT '',
    norm TEXT COLLATE NOCASE DEFAULT '',
    size TEXT DEFAULT '',
    post_date TEXT DEFAULT '',
    forum_name TEXT DEFAULT '',
    fetched_at TEXT DEFAULT '',
    PRIMARY KEY (tid, magnet)
);
CREATE TABLE IF NOT EXISTS sync_state (
    key TEXT PRIMARY KEY,
    last_page INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resource_refs (
    section INTEGER NOT NULL,
    seed_id TEXT NOT NULL,
    movie_id TEXT NOT NULL,
    release_title TEXT NOT NULL,
    detail_url TEXT DEFAULT '',
    size TEXT DEFAULT '',
    published_at TEXT DEFAULT '',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    PRIMARY KEY (section, seed_id)
);
"""

# 索引单独建：idx_magnets_movie_group 依赖 movie_id 列，必须在旧库补列之后执行
_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_magnets_id ON magnets(id);
CREATE INDEX IF NOT EXISTS idx_magnets_category ON magnets(category);
CREATE INDEX IF NOT EXISTS idx_magnets_detail_url ON magnets(detail_url);
CREATE INDEX IF NOT EXISTS idx_magnets_last_seen ON magnets(last_seen_at);
-- published_at：同步增量时按日期捞「已入库的标题」，避免为老资源重复
-- 消耗站点匿名查看额度（2026-11 起每取一条磁力算一次，50 次/验证码）
CREATE INDEX IF NOT EXISTS idx_magnets_published ON magnets(published_at);
-- (movie_id, id, movie_title)：按片名分组浏览要算 COUNT(*)/MAX(id)/MAX(movie_title)，
-- 单列 movie_id 索引不覆盖这三列，SQLite 只能拿索引键逐行回表——全量同步后 99.99%
-- 的磁力都带 movie_id（82 万行实测 35 秒）。并进索引后变成纯覆盖索引扫描，实测
-- 1.5 秒（索引 15MB → 30MB）。
CREATE INDEX IF NOT EXISTS idx_magnets_movie_group ON magnets(movie_id, id, movie_title);
DROP INDEX IF EXISTS idx_magnets_movie;  -- 已被上面更宽的索引取代，避免重复维护
-- (category, movie_id, id, movie_title)：同上，用于带分类过滤的分组浏览（电影/电视剧
-- Tab 默认走这条）。只到 (category, movie_id) 时仍要逐行回表取 movie_title/id，与上面
-- 同样的原因，实测 17.4 秒；补全后 0.9 秒（索引 23MB → 37MB）。
CREATE INDEX IF NOT EXISTS idx_magnets_cat_movie_group
    ON magnets(category, movie_id, id, movie_title);
DROP INDEX IF EXISTS idx_magnets_cat_movie;  -- 已被上面更宽的索引取代
-- 演职人员按人名筛选（「点演员看全部作品」）：movie_id 由主键前缀覆盖，无需再建
CREATE INDEX IF NOT EXISTS idx_people_name ON movie_people(name);
-- 论坛磁力按发布名前缀匹配（norm 列自带 NOCASE，LIKE '前缀%' 可走索引）
CREATE INDEX IF NOT EXISTS idx_forum_norm ON forum_magnets(norm);
CREATE INDEX IF NOT EXISTS idx_refs_section_movie ON resource_refs(section, movie_id);
CREATE INDEX IF NOT EXISTS idx_refs_title ON resource_refs(release_title);
CREATE INDEX IF NOT EXISTS idx_refs_detail_url ON resource_refs(detail_url);
-- 索引用途说明：
--   id               → 无分类过滤时分页"定位本页首行"（覆盖索引，只扫约 10MB；否则深页要全表扫约 300MB）
--   category         → get_stats() 的 GROUP BY category，以及本地库按分类筛选后分页定位本页首行
--                      （id 即 rowid，故该单列索引对 SELECT id 是覆盖索引）
--   last_seen_at     → get_stats() 的 MAX(last_seen_at)
--   (movie_id,id,movie_title) → 按片名分组浏览的 GROUP BY，以及"该片的全部版本"分页定位
--                      （对 SELECT id 与 movie_title 都是覆盖索引）
--   (category,movie_id,id,movie_title) → 按片名分组浏览（GROUP BY movie_id，带分类过滤）
-- 原先还有 title / source 两个索引，但现有查询用不上：关键词检索走 FTS5
-- 虚拟表（见下），不再需要 B-tree 索引；也没有按 source 过滤的语句。
-- 二者在 82 万行时占用约 93MB 并拖慢每行写入，故不再创建，并清理存量。
DROP INDEX IF EXISTS idx_magnets_title;
DROP INDEX IF EXISTS idx_magnets_source;
"""

# ---- FTS5 全文搜索虚拟表 ----
# 用 trigram tokenizer（SQLite 3.50+ 内建，已验证可用），保证子串匹配；
# content='xxx' + content_rowid='xxx' 是 external-content 模式：SQLite **不会**
# 自动跟着主表变更，必须由触发器显式维护（下面 _FTS_TRIGGERS）。
# 之前只建表不建触发器，导致 rebuild 之后新入库的数据全都没进索引——
# 库里有、网页搜不到（2026-11 排查「理查德·阿维顿」时发现）。
_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS fts_magnets USING fts5(
    title, torrent_name, movie_title, category,
    content='magnets', content_rowid='id', tokenize='trigram'
);
CREATE VIRTUAL TABLE IF NOT EXISTS fts_movies USING fts5(
    title, otitle, alias, director, performer,
    content='movies', content_rowid='idcode', tokenize='trigram'
);
"""

# external-content FTS5 的同步触发器：增/删/改都必须显式维护索引，
# 否则新行只在主表里，搜索命中不了（'delete' 指令要带旧值）。
_FTS_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS magnets_fts_ai AFTER INSERT ON magnets BEGIN
    INSERT INTO fts_magnets(rowid, title, torrent_name, movie_title, category)
    VALUES (new.id, new.title, new.torrent_name, new.movie_title, new.category);
END;
CREATE TRIGGER IF NOT EXISTS magnets_fts_ad AFTER DELETE ON magnets BEGIN
    INSERT INTO fts_magnets(fts_magnets, rowid, title, torrent_name, movie_title, category)
    VALUES ('delete', old.id, old.title, old.torrent_name, old.movie_title, old.category);
END;
CREATE TRIGGER IF NOT EXISTS magnets_fts_au AFTER UPDATE ON magnets BEGIN
    INSERT INTO fts_magnets(fts_magnets, rowid, title, torrent_name, movie_title, category)
    VALUES ('delete', old.id, old.title, old.torrent_name, old.movie_title, old.category);
    INSERT INTO fts_magnets(rowid, title, torrent_name, movie_title, category)
    VALUES (new.id, new.title, new.torrent_name, new.movie_title, new.category);
END;
CREATE TRIGGER IF NOT EXISTS movies_fts_ai AFTER INSERT ON movies BEGIN
    INSERT INTO fts_movies(rowid, title, otitle, alias, director, performer)
    VALUES (new.idcode, new.title, new.otitle, new.alias, new.director, new.performer);
END;
CREATE TRIGGER IF NOT EXISTS movies_fts_ad AFTER DELETE ON movies BEGIN
    INSERT INTO fts_movies(fts_movies, rowid, title, otitle, alias, director, performer)
    VALUES ('delete', old.idcode, old.title, old.otitle, old.alias, old.director, old.performer);
END;
CREATE TRIGGER IF NOT EXISTS movies_fts_au AFTER UPDATE ON movies BEGIN
    INSERT INTO fts_movies(fts_movies, rowid, title, otitle, alias, director, performer)
    VALUES ('delete', old.idcode, old.title, old.otitle, old.alias, old.director, old.performer);
    INSERT INTO fts_movies(rowid, title, otitle, alias, director, performer)
    VALUES (new.idcode, new.title, new.otitle, new.alias, new.director, new.performer);
END;
"""


def init_db() -> None:
    with _LOCK:
        with _db() as conn:
            conn.executescript(_SCHEMA)
            # CREATE TABLE IF NOT EXISTS 不会给已存在的表补列，旧库需显式迁移
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(magnets)")}
            for name in ("movie_id", "movie_title"):
                if name not in cols:
                    conn.execute(f"ALTER TABLE magnets ADD COLUMN {name} TEXT DEFAULT ''")
            vcols = {r["name"] for r in conn.execute("PRAGMA table_info(movies)")}
            for name in ("doub_votes", "imdb_votes", "image", "tags", "definition",
                         "release", "writer", "site_updated_at", "video_type",
                         "poster_path"):
                if name not in vcols:
                    conn.execute(f"ALTER TABLE movies ADD COLUMN {name} TEXT DEFAULT ''")
            # detail_ver：详情字段版本。补 tags/definition 之前的旧记录为 0，
            # 会被计入「待拉取」重新抓一次（否则旧片永远筛不出标签和画质）
            if "detail_ver" not in vcols:
                conn.execute("ALTER TABLE movies ADD COLUMN detail_ver INTEGER DEFAULT 0")
            conn.executescript(_INDEXES)
            if not conn.execute("SELECT COUNT(*) FROM resource_refs").fetchone()[0]:
                filled_refs = _backfill_refs_with_conn(conn)
                logger.info("资源引用表首次建立，从历史磁力回填 %d 条", filled_refs)
            # 演职人员表首次出现时，用 movies 里现成的三条字符串回填一次
            # （数据都在库里，不必重新请求站点；只在空表时跑，一次性的）
            if not conn.execute("SELECT COUNT(*) FROM movie_people").fetchone()[0]:
                rows = [dict(r) for r in conn.execute(
                    "SELECT idcode, performer, director, writer FROM movies").fetchall()]
                if rows:
                    filled = replace_people(conn, rows)
                    logger.info("演职人员表首次建立，从影片表现有字段回填 %d 条", filled)
            # ---- FTS5 全文搜索虚拟表 ----
            conn.executescript(_FTS)
            conn.executescript(_FTS_TRIGGERS)
            # 存量库补建触发器后必须重建一次索引，把之前漏掉的行补进来
            # （82 万行 ~17s）。之后由触发器增量维护，靠 settings 标记只跑一次。
            rebuilt = conn.execute(
                "SELECT value FROM settings WHERE key='fts_synced_v2'").fetchone()
            if not rebuilt:
                logger.info("FTS 索引重建（补触发器前的漏索引数据），可能耗时 10–25s …")
                fts_start = time.monotonic()
                conn.execute("INSERT INTO fts_magnets(fts_magnets) VALUES('rebuild')")
                conn.execute("INSERT INTO fts_movies(fts_movies) VALUES('rebuild')")
                conn.execute(
                    "INSERT INTO settings(key, value, updated_at)"
                    " VALUES('fts_synced_v2','1',?)", (_now(),))
                logger.info("FTS rebuild 完成，耗时 %.1fs", time.monotonic() - fts_start)


# ---- FTS5 关键词辅助 ----

def _fts_match_expr(kw: str) -> str:
    """把用户关键词转成安全的 FTS5 MATCH 表达式。

    - 去掉 FTS 保留字符（双引号 / 通配符 @ * - / 括号等）
    - 按空白拆词
    - trigram tokenizer 要求 ≥3 字符才能切出片段，≤2 字的 token 丢弃
      （如"诺兰"/单字），剩余 ≥3 字 token 用 OR 连接短语匹配
    - 所有有效 token 都被过滤时返回 ""（调用方走短词 LIKE 兜底）
    """
    if not kw or not kw.strip():
        return ""
    cleaned = re.sub(r'["*@\-()<>=~]', '', kw)
    tokens = [t for t in re.split(r'\s+', cleaned) if len(t) >= 3]
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens)


def _fts_lookup(conn, kw: str) -> tuple[list[int], list[str]]:
    """FTS5 搜两个表，返回 (magnets_rowids, movie_ids)。

    rowids 是 magnets.id（INT），走 PRIMARY KEY 索引；
    movie_ids 是 movies.idcode（TEXT），走 magnets.movie_id 索引。
    任一查询异常都降级返回空列表，不让 FTS 故障击穿主查询。

    短词（≤2 字，如"中字"/"4K"）trigram 索引切不出片段，只能退回 LIKE 全扫；
    这类关键词在磁力标题里很常见，不能丢，所以保留兜底（比原实现覆盖范围不变）。
    """
    expr = _fts_match_expr(kw)
    rowids, movie_ids = [], []
    if expr:
        try:
            rowids = [r[0] for r in conn.execute(
                "SELECT rowid FROM fts_magnets WHERE fts_magnets MATCH ?", (expr,)).fetchall()]
        except sqlite3.OperationalError as e:
            logger.warning("fts_magnets 查询失败: %s", e)
        try:
            movie_ids = [str(r[0]) for r in conn.execute(
                "SELECT rowid FROM fts_movies WHERE fts_movies MATCH ?", (expr,)).fetchall()]
        except sqlite3.OperationalError as e:
            logger.warning("fts_movies 查询失败: %s", e)

    # 短词兜底：expr 为空（全部 token <3 字）且不是纯 hex（hex 由调用方前缀匹配）
    # 中间空格也去掉（用户输"中 字"应命中"中字"）
    compact = re.sub(r'\s+', '', kw)
    if not expr and compact and not re.fullmatch(r'[0-9a-fA-F]+', compact):
        like_kw = f"%{compact}%"
        try:
            rowids = [r[0] for r in conn.execute(
                "SELECT id FROM magnets WHERE title LIKE ? OR torrent_name LIKE ?"
                " OR movie_title LIKE ? OR category LIKE ?",
                [like_kw] * 4).fetchall()]
            movie_ids = [str(r[0]) for r in conn.execute(
                "SELECT idcode FROM movies WHERE title LIKE ? OR otitle LIKE ?"
                " OR alias LIKE ? OR performer LIKE ? OR director LIKE ?",
                [like_kw] * 5).fetchall()]
        except sqlite3.OperationalError as e:
            logger.warning("短词 LIKE 兜底失败: %s", e)
            rowids, movie_ids = [], []
    return rowids, movie_ids


# SQLite SQLITE_MAX_VARIABLE_NUMBER 默认 999，IN 参数超限会报 "too many SQL variables"。
# 下面函数在参数超过 _SAFE_IN_LIMIT 时建临时表替代 IN 列表，避免超限。
_SAFE_IN_LIMIT = 900


def _safe_in(conn, col: str, values: list) -> tuple[str, list]:
    """返回 (sql_fragment, params)，IN 列表安全地表达 col IN values。

    - values 为空 → ("0", [])（空集合）
    - values ≤ 900 → ("col IN (?,?,...)", values)
    - values > 900 → 建临时表存 values，返回 ("col IN (SELECT v FROM _tmp_xxx)", [])
      调用方必须在同一个 conn 事务里用这个 SQL。
    """
    if not values:
        return "0", []
    if len(values) <= _SAFE_IN_LIMIT:
        return f"{col} IN ({','.join('?' * len(values))})", list(values)
    # 超限 → 临时表
    tmp_name = f"_fts_tmp_{id(values)}"
    conn.execute(f"DROP TABLE IF EXISTS {tmp_name}")
    conn.execute(f"CREATE TEMP TABLE {tmp_name}(v INTEGER)"
                 if isinstance(values[0], int) else
                 f"CREATE TEMP TABLE {tmp_name}(v TEXT)")
    # 分批灌（避免单条 INSERT 也超限）
    for i in range(0, len(values), _SAFE_IN_LIMIT):
        batch = values[i:i + _SAFE_IN_LIMIT]
        conn.executemany(
            f"INSERT INTO {tmp_name}(v) VALUES (?)",
            [(v,) for v in batch])
    return f"{col} IN (SELECT v FROM {tmp_name})", []


_HASH_RE = re.compile(r"btih:([0-9a-fA-F]{40})")


def _hash_of(magnet: str) -> str:
    m = _HASH_RE.search(magnet or "")
    return m.group(1).lower() if m else ""


# 站点对 24 小时内的新资源返回相对时间（如 "9小时前"），入库时统一换算成绝对日期
_REL_RE = re.compile(r"^(\d+)\s*(分钟|小时|天)前?$")
_REL_FIXED = {"刚刚": timedelta(), "昨天": timedelta(days=1), "前天": timedelta(days=2)}
_REL_STEP = {"分钟": timedelta(minutes=1), "小时": timedelta(hours=1),
             "天": timedelta(days=1)}


def _norm_published_at(value: str, base: datetime | None = None) -> str:
    """相对时间（"9小时前"）→ 绝对日期 YYYY-MM-DD；已是日期或无法识别的原样返回。

    base 为换算参照时刻，默认当前时间。
    """
    s = (value or "").strip()
    if not s:
        return ""
    m = _REL_RE.match(s)
    if m:
        delta = _REL_STEP[m.group(2)] * int(m.group(1))
    elif s in _REL_FIXED:
        delta = _REL_FIXED[s]
    else:
        return s
    return ((base or datetime.now()) - delta).strftime("%Y-%m-%d")


def upsert_items(source: str, items) -> int:
    """保存/更新一批条目（Item 或 dict），按 info_hash 去重。

    返回本批新插入的条数（0 表示全部已存在，用于增量同步判断）。
    无磁力或 hash 非法的条目跳过。
    """
    now_dt = datetime.now()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for it in items:
        d = it.to_dict() if hasattr(it, "to_dict") else dict(it)
        magnet = (d.get("magnet") or "").strip()
        h = _hash_of(magnet)
        if not h:
            continue
        extra = d.get("extra") or {}
        trackers = extra.get("trackers") or []
        trackers_json = json.dumps(trackers, ensure_ascii=False) if trackers else ""
        rows.append((
            h, magnet,
            (d.get("title") or "").strip(),
            (d.get("size") or "").strip(),
            _norm_published_at(d.get("published_at"), now_dt),
            (d.get("category") or "").strip(),
            (d.get("detail_url") or "").strip(),
            source,
            (extra.get("torrent_name") or "").strip(),
            trackers_json,
            (extra.get("movie_id") or "").strip(),
            (extra.get("movie_title") or "").strip(),
            now, now,
        ))
    if not rows:
        return 0
    with _LOCK:
        with _db() as conn:
            # 先查已存在的 hash，得到本批真正新增的数量
            hashes = [r[0] for r in rows]
            ph = ",".join("?" * len(hashes))
            existing = {r[0] for r in conn.execute(
                f"SELECT info_hash FROM magnets WHERE info_hash IN ({ph})", hashes)}
            conn.executemany(
                """INSERT INTO magnets (info_hash, magnet, title, size, published_at,
                         category, detail_url, source, torrent_name, trackers,
                         movie_id, movie_title, first_seen_at, last_seen_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(info_hash) DO UPDATE SET
                       last_seen_at=excluded.last_seen_at,
                       title=CASE WHEN excluded.title!='' THEN excluded.title ELSE magnets.title END,
                       size=CASE WHEN excluded.size!='' THEN excluded.size ELSE magnets.size END,
                       -- published_at 首次写入后不再覆盖：站点 24 小时内的条目给的是
                       -- “9小时前”这种相对时间，每次增量换算出的日期会随抓取时刻漂移
                       -- （跨零点时还会差一天），覆盖会让排在最前的片子来回跳动
                       published_at=CASE WHEN magnets.published_at!=''
                           THEN magnets.published_at
                           ELSE excluded.published_at END,
                       category=CASE WHEN excluded.category!='' THEN excluded.category ELSE magnets.category END,
                       detail_url=CASE WHEN excluded.detail_url!='' THEN excluded.detail_url ELSE magnets.detail_url END,
                       torrent_name=CASE WHEN excluded.torrent_name!=''
                           THEN excluded.torrent_name ELSE magnets.torrent_name END,
                       trackers=CASE WHEN excluded.trackers!='' THEN excluded.trackers ELSE magnets.trackers END,
                       movie_id=CASE WHEN excluded.movie_id!='' THEN excluded.movie_id ELSE magnets.movie_id END,
                       movie_title=CASE WHEN excluded.movie_title!=''
                           THEN excluded.movie_title ELSE magnets.movie_title END""",
                rows,
            )
    return len({h for h in hashes if h not in existing})


def upsert_refs(section: int, rows) -> int:
    """保存主站资源引用；磁力可有可无，返回本次新引用数。"""
    now_dt = datetime.now()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    values = []
    for row in rows:
        seed_id = str(row.get("seed_id") or "").strip()
        if not seed_id:
            continue
        values.append((
            section, seed_id,
            str(row.get("movie_id") or "").strip(),
            str(row.get("release_title") or "").strip(),
            str(row.get("detail_url") or "").strip(),
            str(row.get("size") or "").strip(),
            _norm_published_at(row.get("published_at"), now_dt),
            now, now,
        ))
    if not values:
        return 0
    with _LOCK:
        with _db() as conn:
            keys = [(v[0], v[1]) for v in values]
            existing = set()
            for i in range(0, len(keys), 500):
                chunk = keys[i:i + 500]
                ph = ",".join("(?, ?)" for _ in chunk)
                params = [x for pair in chunk for x in pair]
                existing.update(tuple(r) for r in conn.execute(
                    f"SELECT section, seed_id FROM resource_refs WHERE (section, seed_id) IN ({ph})",
                    params).fetchall())
            conn.executemany(
                """INSERT INTO resource_refs
                       (section, seed_id, movie_id, release_title, detail_url, size,
                        published_at, first_seen_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(section, seed_id) DO UPDATE SET
                       movie_id=CASE WHEN excluded.movie_id!='' THEN excluded.movie_id ELSE resource_refs.movie_id END,
                       release_title=CASE WHEN excluded.release_title!='' THEN excluded.release_title ELSE resource_refs.release_title END,
                       detail_url=CASE WHEN excluded.detail_url!='' THEN excluded.detail_url ELSE resource_refs.detail_url END,
                       size=CASE WHEN excluded.size!='' THEN excluded.size ELSE resource_refs.size END,
                       published_at=CASE WHEN resource_refs.published_at!='' THEN resource_refs.published_at ELSE excluded.published_at END,
                       last_seen_at=excluded.last_seen_at""",
                values,
            )
    return len({(v[0], v[1]) for v in values} - existing)


def _backfill_refs_with_conn(conn) -> int:
    total = 0
    batch = []
    cur = conn.execute(
        "SELECT category, detail_url, title, size, published_at, movie_id,"
        " first_seen_at, last_seen_at, info_hash FROM magnets")
    for row in cur:
        section = {"电影": 1, "电视剧": 2}.get(row["category"])
        if not section:
            continue
        match = re.search(r"/tr/(\d+)\.html", row["detail_url"] or "")
        seed_id = match.group(1) if match else "legacy:" + row["info_hash"]
        batch.append((
            section, seed_id, row["movie_id"] or "", row["title"] or "",
            row["detail_url"] or "", row["size"] or "", row["published_at"] or "",
            row["first_seen_at"], row["last_seen_at"],
        ))
        if len(batch) >= 5000:
            conn.executemany(
                "INSERT OR IGNORE INTO resource_refs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                batch)
            total += len(batch)
            batch.clear()
    if batch:
        conn.executemany(
            "INSERT OR IGNORE INTO resource_refs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            batch)
        total += len(batch)
    return total


def backfill_refs_from_magnets() -> int:
    """从历史磁力补建主站资源引用，供后续 115 匹配使用。"""
    with _db() as conn:
        return _backfill_refs_with_conn(conn)


def refs_for_forum_matching() -> list[dict]:
    """返回尚未有磁力的电影资源引用，供 115 论坛库匹配。"""
    with _db() as conn:
        rows = conn.execute(
            """SELECT r.seed_id, r.movie_id, r.release_title, r.detail_url,
                      r.size, r.published_at, r.first_seen_at,
                      COALESCE(v.title, '') AS movie_title
                 FROM resource_refs r
                 LEFT JOIN movies v ON v.idcode = r.movie_id
                 LEFT JOIN magnets m ON m.detail_url = r.detail_url AND m.category = '电影'
                WHERE r.section = 1 AND m.id IS NULL
                ORDER BY r.first_seen_at""").fetchall()
    return [dict(r) for r in rows]


def magnet_map_for_entries(entries, category: str = "") -> tuple[dict, dict]:
    """返回这些资源已入库的磁力映射，供增量同步跳过已抓过的条目。

    站点自 2026-11 起不再在列表里给磁力，每取一条要额外请求一次，且按出口
    IP 每 50 次就要人工过图形验证码。增量同步时先用这张表跳过已入库的资源，
    把额度全留给真正的新条目。

    entries 是 (标题, 详情页 URL) 序列，key 用「标题 + 详情页」而不是只用标题：
    全库有 14560 个标题对应多条磁力（同一部片子多个压制版本），只按标题匹配
    会把同名的另一个版本当成已入库，新种子永久漏掉；而详情页 URL 与磁力
    基本一一对应（14560 个里有 14553 个是 1:1）。
    不用发布日期：站点对 24 小时内的条目返回"9小时前"这种相对时间，每次抓
    都在变，入库时又已换算成绝对日期，拿它当 key 永远查不到——实测电影前
    16 页（320 条）全部落空，每次增量都重新取一遍磁力，50 次额度用光就撞
    验证码。

    返回 (按标题+URL 的映射, 按标题的映射)。后者只在列表缺详情页 URL 时兜底。
    """
    pairs = [(t, u) for t, u in dict.fromkeys((t, u) for t, u in entries if t)]
    if not pairs:
        return {}, {}
    titles = list(dict.fromkeys(t for t, _ in pairs))
    by_key: dict[tuple[str, str], str] = {}
    by_title: dict[str, str] = {}
    where = "title IN ({ph})" if not category else "category=? AND title IN ({ph})"
    with _db() as conn:
        for i in range(0, len(titles), _SAFE_IN_LIMIT):
            batch = titles[i:i + _SAFE_IN_LIMIT]
            ph = ",".join("?" * len(batch))
            args = list(batch) if not category else [category, *batch]
            for r in conn.execute(
                    "SELECT title, detail_url, magnet FROM magnets WHERE "
                    + where.format(ph=ph), args):
                if not (r["title"] and r["magnet"]):
                    continue
                by_key.setdefault((r["title"], r["detail_url"] or ""), r["magnet"])
                by_title.setdefault(r["title"], r["magnet"])
    return by_key, by_title


def blank_movie_id_count(hashes) -> int:
    """给定一批 info_hash，返回其中 movie_id 仍为空的行数。

    站点改动影片链接字段（aurl1 → mv）后，用旧解析写进库的行 movie_id 为空、
    在海报墙的分组视图里看不到。增量更新把这类页视为"待修复、仍有进展"，
    才能一路补完受影响区间，而不是连续 10 页无新资源就提前收工。
    """
    hashes = [h for h in hashes if h]
    if not hashes:
        return 0
    with _db() as conn:
        ph = ",".join("?" * len(hashes))
        return conn.execute(
            f"SELECT COUNT(*) FROM magnets WHERE info_hash IN ({ph})"
            f" AND movie_id = ''", hashes).fetchone()[0]


# ---- 种子画质桶（quality.py）----
#
# 只服务于「电影详情页按画质筛这部片子的磁力」。一部影片平均 8.8 个版本
# （实测分布：3.5 万部只有 1 个版本，最长尾的电视剧 2117 个），所以**不落库、
# 不回填**：查询时对这部影片的几十行跑一遍 quality.classify 就够了（毫秒级）。
# 全库 82 万行要是也想按画质筛，再考虑加列+索引（那时才值得付出回填 40 秒的代价）。

def _quality_udf(title) -> str:
    """注册给 SQLite 的画质分类函数（供 WHERE/GROUP BY 直接用）。"""
    return quality.classify(title if isinstance(title, str) else "")


def _register_quality(conn: sqlite3.Connection) -> None:
    quality.register_udf(conn, "quality_bucket")


def quality_counts(movie_id: str) -> dict[str, int]:
    """某部影片各画质桶的版本数（详情页筛选条用）。

    只返回 count>0 的桶，顺序按 quality.BUCKETS（画质从高到低）。
    走 idx_magnets_movie_group 只扫这部影片的行，不触全表。
    """
    if not movie_id:
        return {}
    with _db() as conn:
        _register_quality(conn)
        rows = conn.execute(
            "SELECT quality_bucket(title), COUNT(*) FROM magnets "
            "WHERE movie_id = ? GROUP BY 1", (movie_id,)).fetchall()
    got = {r[0]: r[1] for r in rows}
    return {b: got[b] for b in quality.BUCKETS if got.get(b)}


def magnets_for_movie(movie_id: str, quality_bucket: str = "",
                      limit: int = 200, offset: int = 0):
    """取某部影片的磁力版本（对外开放 API 与 115 转存共用）。

    quality_bucket 非空时只返回该画质桶（见 quality.py），过滤走 SQL 里注册的
    quality_bucket() 函数，只扫这部影片的行（走 idx_magnets_movie_group）。
    返回 (rows, total)，rows 按入库先后倒序。
    """
    if not movie_id:
        return [], 0
    conds, params = ["movie_id = ?"], [movie_id]
    if quality_bucket:
        conds.append("quality_bucket(title) = ?")
        params.append(quality_bucket)
    where = " AND ".join(conds)
    with _db() as conn:
        if quality_bucket:
            _register_quality(conn)
        total = conn.execute(
            f"SELECT COUNT(*) FROM magnets WHERE {where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT info_hash, magnet, title, size, published_at, category,"
            f"       torrent_name, detail_url"
            f"  FROM magnets WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            [*params, max(1, limit), max(0, offset)]).fetchall()
    return rows, total


def magnet_by_hash(info_hash: str):
    """按 info_hash 精确取单条磁力（唯一键，返回一行或 None）。

    对外开放 API 用；info_hash 统一小写比对（入库时已小写）。
    """
    h = (info_hash or "").strip().lower()
    if not h:
        return None
    with _db() as conn:
        return conn.execute(
            "SELECT info_hash, magnet, title, size, published_at, category,"
            "       torrent_name, detail_url FROM magnets WHERE info_hash = ?",
            (h,)).fetchone()


# ---- 论坛磁力索引（115transfer 论坛监控库导入） ----

# 2bt0 发布名归一化：论坛帖标题把方括号里的「+」写成「/」
# （如「[国语配音+中文字幕]」↔「[国语配音/中文字幕]」），其余完全一致。
# 实测最近两周电影原始前缀命中 66.5%，换掉这个符号后约 88%。
def forum_norm(title: str) -> str:
    return (title or "").strip().replace("+", "/").replace("＋", "/")


_FORUM_LIKE_ESCAPE = str.maketrans({"\\": r"\\", "%": r"\%", "_": r"\_"})


def forum_upsert(rows: list[tuple]) -> int:
    """批量写入论坛磁力（tid, magnet, title, norm, size, post_date, forum_name, fetched_at）。

    主键 (tid, magnet)：同一帖里的磁力可有多条，重复导入时覆盖元数据。
    """
    if not rows:
        return 0
    with _LOCK:
        with _db() as conn:
            conn.executemany(
                """INSERT INTO forum_magnets
                       (tid, magnet, title, norm, size, post_date, forum_name, fetched_at)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(tid, magnet) DO UPDATE SET
                       title=excluded.title, norm=excluded.norm, size=excluded.size,
                       post_date=excluded.post_date, forum_name=excluded.forum_name,
                       fetched_at=excluded.fetched_at""",
                rows,
            )
    return len(rows)


def forum_magnet_for_title(title: str) -> str:
    """按 2bt0 发布名从论坛库取磁力（帖子标题以发布名开头即命中）。

    同一发布名有多帖时取最新发布的；没有命中返回空串。
    """
    key = forum_norm(title)
    if not key:
        return ""
    pattern = key.translate(_FORUM_LIKE_ESCAPE) + "%"
    with _db() as conn:
        row = conn.execute(
            "SELECT magnet FROM forum_magnets WHERE norm LIKE ? ESCAPE '\\'"
            " ORDER BY tid DESC LIMIT 1", (pattern,)).fetchone()
    return row["magnet"] if row else ""


def forum_stats() -> dict:
    """论坛磁力索引概况：条数、上次导入时间、源库更新时间。"""
    with _db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM forum_magnets").fetchone()[0]
    return {"rows": n,
            "imported_at": get_setting("forum.imported_at", ""),
            "source_updated_at": get_setting("forum.source_updated_at", "")}


def query_items(page: int = 1, keyword: str = "", category: str = "",
                movie_id: str = "", page_size: int = 20, quality_bucket: str = ""):
    """查询本地库（按入库先后倒序）。

    keyword 模糊匹配标题/种子名/影片名/分类/演职人员；
    category 为精确分类过滤（如"电影"）；
    movie_id 过滤某部影片的全部版本；quality_bucket 按画质桶过滤（见 quality.py）。
    返回 (rows, total)。
    """
    conds: list[str] = []
    params: list = []
    if category:
        conds.append("category = ?")
        params.append(category)
    if movie_id:
        conds.append("movie_id = ?")
        params.append(movie_id)
    if quality_bucket:
        # 只对这部影片的行跑分类器（走 idx_magnets_movie_group 定位，行数很少）
        conds.append("quality_bucket(title) = ?")
        params.append(quality_bucket)

    with _db() as conn:
        if quality_bucket:
            _register_quality(conn)   # quality_bucket() 只有这时才用得上
        if keyword:
            # 关键词正好是分类名（"电影"/"电视剧"）时直接走分类索引，避免文本全扫
            compact = re.sub(r'\s+', '', keyword)
            if compact and conn.execute(
                    "SELECT 1 FROM magnets WHERE category = ? LIMIT 1",
                    (compact,)).fetchone():
                conds.append("category = ?")
                params.append(compact)
            else:
                # FTS5 两阶段：先拿 id 集合，再走主表索引回查。
                # _safe_in 在同一连接里建临时表（超 900 值时），保证主查询能看到。
                rowids, movie_ids = _fts_lookup(conn, keyword)
                fts_conds: list[str] = []
                fts_params: list = []
                if rowids:
                    c, p = _safe_in(conn, "id", rowids)
                    fts_conds.append(c)
                    fts_params.extend(p)
                if movie_ids:
                    c, p = _safe_in(conn, "movie_id", movie_ids)
                    fts_conds.append(c)
                    fts_params.extend(p)
                # info_hash 不进 FTS——纯 hex 关键词（像 hash 片段）前缀匹配走 UNIQUE 索引。
                # 用 GLOB（大小写敏感、无 LIKE 的 NOCASE 优化限制），BINARY 索引能直接定位
                if re.fullmatch(r'[0-9a-fA-F]+', keyword):
                    fts_conds.append("info_hash GLOB ?")
                    fts_params.append(f"{keyword.lower()}*")
                if not fts_conds:
                    conds.append("0")
                else:
                    conds.append("(" + " OR ".join(fts_conds) + ")")
                    params.extend(fts_params)

        where = " AND ".join(conds) or "1=1"
        offset = (page - 1) * page_size
        total = conn.execute(
            f"SELECT COUNT(*) FROM magnets WHERE {where}", params).fetchone()[0]
        # 两步分页：统一适用——FTS 关键词分支现在也是 id IN (...)，
        # SQLite 能走索引定位本页首行，两步分页同样高效。
        anchor = conn.execute(
            f"SELECT id FROM magnets WHERE {where} ORDER BY id DESC LIMIT 1 OFFSET ?",
            [*params, offset],
        ).fetchone()
        rows = [] if anchor is None else conn.execute(
            f"SELECT * FROM magnets WHERE {where} AND id <= ? ORDER BY id DESC LIMIT ?",
            [*params, anchor[0], page_size],
        ).fetchall()
    return rows, total


def search_items(keyword: str, limit: int = 3, offset: int = 0):
    """按片名/种子名搜索，标题命中优先（供企业微信搜片用）。

    与 query_items 的 FTS 不同：只匹配 magnets 自身字段，不会因为演职人员
    同名（如导演 Joshua Oppenheimer）把无关影片排到前面。
    排序：片名完全一致 → 片名前缀 → 标题包含 → 其余，同组按入库倒序。
    """
    kw = (keyword or "").strip()
    if not kw:
        return [], 0
    like, prefix = f"%{kw}%", f"{kw}%"
    with _db() as conn:
        total = conn.execute(
            "SELECT COUNT(*) FROM magnets WHERE title LIKE ? OR movie_title LIKE ?",
            (like, like)).fetchone()[0]
        rows = conn.execute(
            "SELECT * FROM magnets WHERE title LIKE ? OR movie_title LIKE ? "
            "ORDER BY CASE WHEN movie_title = ? THEN 0 "
            "WHEN movie_title LIKE ? THEN 1 "
            "WHEN title LIKE ? THEN 2 ELSE 3 END, id DESC LIMIT ? OFFSET ?",
            (like, like, kw, prefix, like, limit, max(0, offset))).fetchall()
    return rows, total


_STATS_TTL = 15  # 秒：库统计缓存时长（避免高频轮询反复全表扫描）
_stats_cache: dict = {"t": 0.0, "data": None}


def get_stats() -> dict:
    """库统计：总数、分类分布、数据库文件大小、最近入库时间（15s 缓存）"""
    now = time.monotonic()
    cached = _stats_cache["data"]
    if cached is not None and now - _stats_cache["t"] < _STATS_TTL:
        return cached
    with _db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM magnets").fetchone()[0]
        by_cat = {r[0] or "未分类": r[1] for r in conn.execute(
            "SELECT category, COUNT(*) FROM magnets GROUP BY category")}
        last_seen = conn.execute(
            "SELECT MAX(last_seen_at) FROM magnets").fetchone()[0] or ""
    try:
        size_mb = round(_db_path().stat().st_size / 1048576, 1)
    except OSError:
        size_mb = 0
    result = {"total": total, "by_category": by_cat,
              "db_size_mb": size_mb, "last_seen": last_seen}
    _stats_cache.update(t=now, data=result)
    return result


# ---- 影片（movies）：站点 getVideoDetail 接口的影片维度元数据 ----

# 与 movies 表列一一对应（idcode 是主键，其余为详情字段）
# 站点字段名 → 列名：edit=编剧、updated_at=站点侧更新时间、type=板块标记（1电影/2电视剧）、
# poster_path 由 posters.ensure() 下载后写入（不来自接口）
_MOVIE_FIELDS = ("idcode", "title", "otitle", "alias", "years", "category", "area",
                 "language", "episodes", "long_time", "doub_score", "doub_votes",
                 "imdb_id", "imdb_score", "imdb_votes", "image",
                 "director", "performer", "abstract", "tags", "definition",
                 "release", "writer", "site_updated_at", "video_type", "poster_path")

# 详情数据版本：加了 tags/definition 之后递增，库内低于此值的记录会重新拉取
# 2 = 增加 release/writer/site_updated_at/video_type，并补本地海报
DETAIL_VER = 2


# 演职人员：站点把主演/导演/编剧各给成一条逗号分隔的字符串（编剧字段逗号后还带
# 空格），拆成独立记录后用 movie_people 精确筛选、点人名看全部作品
_PEOPLE_COLS = (("performer", "演员"), ("director", "导演"), ("writer", "编剧"))


def _split_people(value: str) -> list[str]:
    return [n.strip() for n in re.split(r"[,，]", str(value or "")) if n.strip()]


def replace_people(conn, rows: list[dict]) -> int:
    """重建这几部影片的演职人员记录（先删后插，避免站点删掉某人后留下残影）"""
    ids = [str(r.get("idcode") or "").strip() for r in rows]
    ids = [i for i in ids if i]
    if not ids:
        return 0
    conn.execute(f"DELETE FROM movie_people WHERE movie_id IN ({','.join('?' * len(ids))})",
                 ids)
    values = [(mid, role, i, name)
              for r in rows if (mid := str(r.get("idcode") or "").strip())
              for col, role in _PEOPLE_COLS
              for i, name in enumerate(_split_people(r.get(col)))]
    if values:
        conn.executemany("INSERT OR REPLACE INTO movie_people"
                         " (movie_id, role, ord, name) VALUES (?,?,?,?)", values)
    return len(values)


def upsert_movies(rows: list[dict]) -> int:
    """保存/更新一批影片详情，按 idcode 覆盖。返回写入条数。"""
    values = [tuple(str(r.get(f) or "").strip() for f in _MOVIE_FIELDS) + (_now(), DETAIL_VER)
              for r in rows if str(r.get("idcode") or "").strip()]
    if not values:
        return 0
    cols = ", ".join(_MOVIE_FIELDS) + ", fetched_at, detail_ver"
    ph = ",".join("?" * (len(_MOVIE_FIELDS) + 2))
    # poster_path 只有海报下载成功时才有值，空值不能覆盖已缓存的那份（否则重拉一次
    # 就会把本地海报"弄丢"，页面又回落到图床）
    updates = ", ".join(f"{f}=excluded.{f}"
                        for f in _MOVIE_FIELDS[1:] if f != "poster_path")
    updates += (", poster_path=CASE WHEN excluded.poster_path != ''"
                " THEN excluded.poster_path ELSE movies.poster_path END")
    with _LOCK:
        with _db() as conn:
            conn.executemany(
                f"""INSERT INTO movies ({cols}) VALUES ({ph})
                    ON CONFLICT(idcode) DO UPDATE SET {updates},
                        fetched_at=excluded.fetched_at,
                        detail_ver=excluded.detail_ver""",
                values,
            )
            replace_people(conn, rows)  # 主演/导演/编剧拆成独立记录
    return len(values)


def ensure_movie_refs(rows, video_type: str) -> int:
    """把列表里发现的影片先登记为待拉详情，允许暂时没有磁力。"""
    refs = {}
    for row in rows:
        movie_id = str(row.get("movie_id") or "").strip()
        if movie_id.isdigit():
            refs[movie_id] = str(row.get("movie_title") or "").strip()
    if not refs:
        return 0
    with _LOCK:
        with _db() as conn:
            ids = list(refs)
            ph = ",".join("?" * len(ids))
            existing = {r[0] for r in conn.execute(
                f"SELECT idcode FROM movies WHERE idcode IN ({ph})", ids)}
            conn.executemany(
                """INSERT INTO movies (idcode, title, video_type, detail_ver, fetched_at)
                   VALUES (?, ?, ?, 0, '')
                   ON CONFLICT(idcode) DO UPDATE SET
                       title=CASE WHEN movies.title='' THEN excluded.title ELSE movies.title END,
                       video_type=CASE WHEN movies.video_type='' THEN excluded.video_type ELSE movies.video_type END
                   WHERE movies.detail_ver < ?""",
                [(mid, refs[mid], video_type, DETAIL_VER) for mid in ids],
            )
    return len(set(ids) - existing)


def pending_movie_ids(category: str = "") -> list[str]:
    """列表里出现过、但详情没拉过（或版本过旧需重拉）的影片 id。"""
    params: list = [DETAIL_VER]
    if category:
        video_type = {"电影": "1", "电视剧": "2"}.get(category, "")
        sql = ("SELECT idcode FROM movies WHERE detail_ver < ? AND video_type = ?"
               " UNION SELECT DISTINCT m.movie_id FROM magnets m"
               " LEFT JOIN movies v ON v.idcode = m.movie_id"
               " WHERE m.movie_id != '' AND m.category = ?"
               " AND (v.idcode IS NULL OR v.detail_ver < ?)")
        params.extend([video_type, category, DETAIL_VER])
    else:
        sql = ("SELECT idcode FROM movies WHERE detail_ver < ?"
               " UNION SELECT DISTINCT m.movie_id FROM magnets m"
               " LEFT JOIN movies v ON v.idcode = m.movie_id"
               " WHERE m.movie_id != ''"
               " AND (v.idcode IS NULL OR v.detail_ver < ?)")
        params.append(DETAIL_VER)
    with _db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [r[0] for r in rows]


def get_movie(idcode: str):
    """取一部影片的详情（无则返回 None）"""
    with _db() as conn:
        row = conn.execute("SELECT * FROM movies WHERE idcode = ?", (idcode,)).fetchone()
    return dict(row) if row else None


_movie_stats_cache: dict = {}  # category(或 "" 表示全部) → (monotonic, data)


def movie_stats(category: str = "") -> dict:
    """影片维度统计：列表或种子里涉及的去重影片数、已入库详情数、待拉取数（15s 缓存）。

    category 非空时只统计该分类（电影/电视剧），供板块卡片分别显示详情进度。
    """
    now = time.monotonic()
    hit = _movie_stats_cache.get(category)
    if hit is not None and now - hit[0] < _STATS_TTL:
        return hit[1]
    if category:
        video_type = {"电影": "1", "电视剧": "2"}.get(category, "")
        ids_sql = ("SELECT movie_id AS id FROM magnets"
                   " WHERE movie_id > '' AND category = ?"
                   " UNION SELECT idcode AS id FROM movies WHERE video_type = ?")
        params: list = [category, video_type]
    else:
        ids_sql = ("SELECT movie_id AS id FROM magnets WHERE movie_id > ''"
                   " UNION SELECT idcode AS id FROM movies")
        params = []
    sql = (f"WITH ids AS ({ids_sql})"
           " SELECT COUNT(*), COALESCE(SUM(CASE WHEN v.idcode IS NULL"
           f" OR v.detail_ver < {DETAIL_VER} THEN 1 ELSE 0 END), 0)"
           " FROM ids LEFT JOIN movies v ON v.idcode = ids.id")
    with _db() as conn:
        wanted, pending = conn.execute(sql, params).fetchone()
    # 待拉取的必然也在 wanted 里，相减即已入库，省一次全表 COUNT
    result = {"fetched": wanted - pending, "wanted": wanted, "pending": pending}
    _movie_stats_cache[category] = (now, result)
    return result


def invalidate_movie_stats() -> None:
    """清空影片统计与筛选选项缓存（详情批量入库后调用，避免页面继续显示旧数字）"""
    _movie_stats_cache.clear()
    _filter_options_cache.clear()


# 海报墙排序：值 → ORDER BY 表达式。last/versions 取自分组结果，可以先分页再
# 连 movies（只连本页 24 行）；score/years/votes 在 movies 表里，必须先连接全部组再排序。
_GROUP_SORT_EXPR = {
    # 「最新入库」按站点发布日期（published_at，统一 YYYY-MM-DD）排，而不是插入 id。
    # 增量同步撞验证码会拆成多段，最后一段插入的往往是老页资源（第 14–20 页），
    # 按 id 排序会把它们顶到最前，站点真正的新片反而沉底（2026-11 用户反馈
    # "电影库增量完好像没更新"）。同一天内仍用 last_id 兜底，保证分页稳定。
    "last": "last_pub",
    "versions": "versions",
    "score": "CAST(m.doub_score AS REAL)",
    "years": "CAST(m.years AS INTEGER)",
    "votes": "CAST(m.doub_votes AS INTEGER)",
}
_SORTS_NEEDING_MOVIES = {"score", "years", "votes"}


def _query_detail_groups(category: str, video_type: str, page: int, keyword: str,
                         page_size: int, sort: str, filters: dict | None,
                         person: str):
    conds, params = ["v.video_type = ?"], [video_type]
    if person:
        conds.append("v.idcode IN (SELECT movie_id FROM movie_people WHERE name = ?)")
        params.append(person)
    mconds, mparams = [], []
    for key, value in (filters or {}).items():
        if not value:
            continue
        cond = _filter_cond(key, value)
        if cond:
            mconds.append(cond[0])
            mparams += cond[1]
    if mconds:
        conds.append("v.idcode IN (SELECT idcode FROM movies WHERE "
                     + " AND ".join(mconds) + ")")
        params += mparams
    with _db() as conn:
        if keyword:
            compact = re.sub(r'\s+', '', keyword)
            if compact != category:
                rowids, movie_ids = _fts_lookup(conn, keyword)
                fts_conds, fts_params = [], []
                if keyword.isdigit():
                    fts_conds.append("v.idcode = ?")
                    fts_params.append(keyword)
                if rowids:
                    c, p = _safe_in(conn, "m.id", rowids)
                    fts_conds.append(c)
                    fts_params.extend(p)
                if movie_ids:
                    c, p = _safe_in(conn, "v.idcode", movie_ids)
                    fts_conds.append(c)
                    fts_params.extend(p)
                if fts_conds:
                    conds.append("(" + " OR ".join(fts_conds) + ")")
                    params.extend(fts_params)
                else:
                    conds.append("0")
        where = " AND ".join(conds)
        sort = sort if sort in _GROUP_SORT_EXPR else "last"
        group_sql = (f"SELECT v.idcode AS movie_id, MAX(v.title) AS movie_title,"
                     f" COUNT(m.id) AS versions, MAX(m.id) AS last_id,"
                     f" COALESCE(MAX(m.published_at), substr(v.fetched_at, 1, 10)) AS last_pub"
                     f" FROM movies v LEFT JOIN magnets m"
                     " ON m.movie_id = v.idcode AND m.category = ?"
                     f" WHERE {where} GROUP BY v.idcode")
        fields = ("g.movie_id, COALESCE(NULLIF(m.title, ''), g.movie_title) AS title,"
                  " g.versions, m.image, m.poster_path, m.years, m.doub_score")
        group_params = [category, *params]
        total = conn.execute(f"SELECT COUNT(*) FROM ({group_sql})", group_params).fetchone()[0]
        if sort in _SORTS_NEEDING_MOVIES:
            rows = conn.execute(
                f"""SELECT {fields} FROM ({group_sql}) g
                    LEFT JOIN movies m ON m.idcode = g.movie_id
                    ORDER BY {_GROUP_SORT_EXPR[sort]} DESC, g.last_id DESC
                    LIMIT ? OFFSET ?""",
                [*group_params, page_size, (page - 1) * page_size]).fetchall()
        else:
            rows = conn.execute(
                f"""SELECT {fields} FROM (
                        {group_sql}
                        ORDER BY {_GROUP_SORT_EXPR[sort]} DESC, last_id DESC
                        LIMIT ? OFFSET ?) g
                    LEFT JOIN movies m ON m.idcode = g.movie_id""",
                [*group_params, page_size, (page - 1) * page_size]).fetchall()
    return rows, total


# ---- 筛选条（分类参考主站 2bt0.com 影片库筛选，去掉「仅显示网盘资源」）----

# 五组标签及先后顺序，与站点 getVideoTypeList 的 t1~t5 一致
FILTER_GROUPS = (
    ("ftype", "影视类型", ("喜剧", "剧情", "动作", "爱情", "科幻", "动画", "悬疑", "惊悚",
                       "恐怖", "犯罪", "同性", "音乐", "歌舞", "传记", "历史", "战争",
                       "西部", "奇幻", "冒险", "灾难", "武侠", "真人秀", "纪录片")),
    ("farea", "制片地区", ("大陆", "欧美", "美国", "香港", "台湾", "日本", "韩国", "英国",
                       "法国", "德国", "西班牙", "印度", "泰国", "俄罗斯", "加拿大",
                       "澳大利亚", "瑞典", "巴西")),
    ("fyears", "上映年份", ("近三年", "2026", "2025", "2024", "2023", "2022", "2021", "2020",
                        "2019", "2018", "2017", "20年代", "10年代", "00年代", "90年代",
                        "80年代", "更早")),
    ("fquality", "资源画质", ("HDTV", "WEB-1080P", "WEB-4K", "1080P蓝光", "1080P-Remux",
                          "4K蓝光", "4K-Remux", "3D", "杜比视界", "蓝光原盘",
                          "4K蓝光原盘", "枪版")),
    ("ftag", "影视标签", ("心理", "冷门", "人性", "丧尸", "搞笑", "吸血鬼", "温情", "魔幻")),
)

# 站点标签「大陆/香港/台湾」在库里存的是全称；「欧美」是聚合标签，按一组国家匹配
_AREA_RENAME = {"大陆": "中国大陆", "香港": "中国香港", "台湾": "中国台湾"}
_AREA_ALIAS = {v: k for k, v in _AREA_RENAME.items()}
_AREA_EUROPE = ("美国", "英国", "法国", "德国", "意大利", "西班牙", "葡萄牙", "荷兰",
                "比利时", "瑞士", "奥地利", "瑞典", "挪威", "丹麦", "芬兰", "波兰",
                "爱尔兰", "卢森堡", "希腊", "捷克", "俄罗斯", "加拿大", "澳大利亚",
                "新西兰")
_TERM_SPLIT = re.compile(r"[,，、]+")


def _split_terms(value: str) -> list[str]:
    """拆分逗号/顿号分隔的多值字段（类型、地区、画质、标签都是这种格式）"""
    return [t.strip() for t in _TERM_SPLIT.split(value or "") if t.strip()]


def _filter_cond(key: str, value) -> tuple[str, list] | None:
    """把一个筛选项翻译成 movies 表的 WHERE 条件（无法识别时返回 None）"""
    if key == "ftype":
        return "category LIKE ?", [f"%{value}%"]
    if key == "farea":
        if value == "欧美":
            return ("(" + " OR ".join("area LIKE ?" for _ in _AREA_EUROPE) + ")",
                    [f"%{a}%" for a in _AREA_EUROPE])
        return "area LIKE ?", [f"%{_AREA_RENAME.get(str(value), value)}%"]
    if key == "fquality":
        return "definition LIKE ?", [f"%{value}%"]
    if key == "ftag":
        return "tags LIKE ?", [f"%{value}%"]
    if key == "fyears":
        s = str(value)
        if s == "近三年":
            return "CAST(years AS INTEGER) >= ?", [datetime.now().year - 2]
        if s == "更早":
            # 0 是空值/非数字年份转出来的，需要排除
            return "CAST(years AS INTEGER) < 1980 AND CAST(years AS INTEGER) > 0", []
        if re.fullmatch(r"\d{4}", s):
            return "years LIKE ?", [f"{s}%"]
        m = re.fullmatch(r"(\d{2})年代", s)
        if m:
            start = int(m.group(1))
            start = start + 1900 if start >= 30 else start + 2000
            return "CAST(years AS INTEGER) BETWEEN ? AND ?", [start, start + 9]
    elif key == "votes_min":
        return "CAST(doub_votes AS INTEGER) >= ?", [int(value)]
    elif key == "score_min":
        return "CAST(doub_score AS REAL) >= ?", [float(value)]
    elif key == "score_max":
        return "CAST(doub_score AS REAL) <= ?", [float(value)]
    elif key == "imdb_only":
        return "imdb_score != '' AND imdb_score != '0'", []
    return None


def query_groups(page: int = 1, keyword: str = "", category: str = "",
                 page_size: int = 20, sort: str = "last", filters: dict | None = None,
                 person: str = ""):
    """按影片分组浏览本地库：每组＝一部影片及其版本数。

    sort：last=最新入库（默认）/ score=豆瓣评分 / votes=评分人数 / years=年份 /
          versions=版本数。
    person：按演职人员姓名精确筛选（演员/导演/编剧任一角色），见 movie_people。
    filters：筛选条条件（ftype/farea/fyears/fquality/ftag/votes_min/score_min/
            score_max/imdb_only），值来自文件名前缀，除高级筛选项外都是标签文字。
    海报、年份、评分取自 movies 表，未拉取详情的影片这几个字段为空（前端占位）。
    keyword 除片名/种子名/影片 id 外，还匹配影片的原名、别名、导演、主演。
    返回 (rows, total_groups)。
    """
    if category in ("电影", "电视剧"):
        return _query_detail_groups(category, "1" if category == "电影" else "2",
                                    page, keyword, page_size, sort, filters, person)
    conds, params = ["movie_id > ''"], []
    if category:
        conds.append("category = ?")
        params.append(category)
    if person:
        # 人名精确匹配（走 idx_people_name），不受 LIKE 子串干扰
        conds.append("movie_id IN (SELECT movie_id FROM movie_people WHERE name = ?)")
        params.append(person)
    # 影片级条件（类型/地区/年份/画质/标签/评分…）都落在 movies 表，用非相关
    # IN 子查询过滤，SQLite 只会求值一次并建临时索引，不影响分组扫描
    mconds, mparams = [], []
    for key, value in (filters or {}).items():
        if not value:
            continue
        cond = _filter_cond(key, value)
        if cond:
            mconds.append(cond[0])
            mparams += cond[1]
    if mconds:
        conds.append("movie_id IN (SELECT idcode FROM movies WHERE "
                     + " AND ".join(mconds) + ")")
        params += mparams
    if keyword:
        # keyword 在下面的 with 块里处理（临时表需要同一连接）
        pass
    where = " AND ".join(conds)
    sort = sort if sort in _GROUP_SORT_EXPR else "last"
    group_sql = (f"SELECT movie_id, MAX(movie_title) AS movie_title,"
                 f"       COUNT(*) AS versions, MAX(id) AS last_id,"
                 f"       MAX(published_at) AS last_pub"
                 f" FROM magnets WHERE {where} GROUP BY movie_id")
    fields = ("g.movie_id, COALESCE(NULLIF(m.title, ''), g.movie_title) AS title,"
              " g.versions, m.image, m.poster_path, m.years, m.doub_score")
    with _db() as conn:
        if keyword:
            # 关键词正好是分类名（"电影"/"电视剧"）时直接走分类索引，避免文本全扫
            compact = re.sub(r'\s+', '', keyword)
            if compact and conn.execute(
                    "SELECT 1 FROM magnets WHERE category = ? LIMIT 1",
                    (compact,)).fetchone():
                conds.append("category = ?")
                params.append(compact)
            else:
                # FTS5 两阶段：先拿 id 集合再走主表索引。
                # query_groups 的 keyword 原本还要 movie_id LIKE ?（直接搜影片 idcode）——
                # fts_movies.content_rowid='idcode'，MATCH 返回的 rowid 就是 movies.idcode，
                # 正好等于 magnets.movie_id 字段值，自动覆盖这个语义。
                rowids, movie_ids = _fts_lookup(conn, keyword)
                fts_conds: list[str] = []
                fts_params: list = []
                if rowids:
                    c, p = _safe_in(conn, "id", rowids)
                    fts_conds.append(c)
                    fts_params.extend(p)
                if movie_ids:
                    c, p = _safe_in(conn, "movie_id", movie_ids)
                    fts_conds.append(c)
                    fts_params.extend(p)
                if not fts_conds:
                    conds.append("0")
                else:
                    conds.append("(" + " OR ".join(fts_conds) + ")")
                    params.extend(fts_params)
            where = " AND ".join(conds)
            group_sql = (f"SELECT movie_id, MAX(movie_title) AS movie_title,"
                         f"       COUNT(*) AS versions, MAX(id) AS last_id,"
                         f"       MAX(published_at) AS last_pub"
                         f" FROM magnets WHERE {where} GROUP BY movie_id")
        total = conn.execute(
            f"SELECT COUNT(DISTINCT movie_id) FROM magnets WHERE {where}",
            params).fetchone()[0]
        if sort in _SORTS_NEEDING_MOVIES:
            rows = conn.execute(
                f"""SELECT {fields} FROM ({group_sql}) g
                    LEFT JOIN movies m ON m.idcode = g.movie_id
                    ORDER BY {_GROUP_SORT_EXPR[sort]} DESC, g.last_id DESC
                    LIMIT ? OFFSET ?""",
                [*params, page_size, (page - 1) * page_size]).fetchall()
        else:
            rows = conn.execute(
                f"""SELECT {fields} FROM (
                        {group_sql}
                        ORDER BY {_GROUP_SORT_EXPR[sort]} DESC, last_id DESC
                        LIMIT ? OFFSET ?) g
                    LEFT JOIN movies m ON m.idcode = g.movie_id""",
                [*params, page_size, (page - 1) * page_size]).fetchall()
    return rows, total


_FILTER_TTL = 120  # 秒：筛选选项缓存时长（聚合要扫一遍影片表）
_filter_options_cache: dict = {}


def filter_options(category: str = "") -> dict:
    """筛选条的可选项：只列出本地库确实有数据的标签，按站点顺序排列。

    category 为空时统计全部影片。没拉过详情的影片没有这些字段，自然不会出现在
    选项里，所以每个选项点下去都能出结果；站点分类之外、库里确实存在的值补在末尾。
    """
    now = time.monotonic()
    hit = _filter_options_cache.get(category)
    if hit is not None and now - hit[0] < _FILTER_TTL:
        return hit[1]

    counters: dict[str, dict[str, int]] = {key: {} for key, _, _ in FILTER_GROUPS}
    if category in ("电影", "电视剧"):
        sql = ("SELECT v.category, v.area, v.years, v.definition, v.tags"
               " FROM movies v WHERE v.video_type = ?")
        params: list = ["1" if category == "电影" else "2"]
    else:
        # 电影仍只统计被种子引用过的影片；电视剧允许无磁力详情参与筛选。
        sql = ("SELECT v.category, v.area, v.years, v.definition, v.tags FROM movies v"
               " WHERE v.idcode IN (SELECT DISTINCT movie_id FROM magnets"
               "                    WHERE movie_id > ''")
        params = []
        if category:
            sql += " AND category = ?"
            params.append(category)
        sql += ")"
    with _db() as conn:
        for row in conn.execute(sql, params):
            for term in _split_terms(row["category"]):
                counters["ftype"][term] = counters["ftype"].get(term, 0) + 1
            for term in _split_terms(row["area"]):
                term = _AREA_ALIAS.get(term, term)  # 中国大陆 → 大陆（站点口径）
                counters["farea"][term] = counters["farea"].get(term, 0) + 1
            for term in _split_terms(row["definition"]):
                counters["fquality"][term] = counters["fquality"].get(term, 0) + 1
            for term in _split_terms(row["tags"]):
                counters["ftag"][term] = counters["ftag"].get(term, 0) + 1
            m = re.match(r"(\d{4})", (row["years"] or "").strip())
            if m:
                counters["fyears"][m.group(1)] = counters["fyears"].get(m.group(1), 0) + 1

    # 年份里有几个区间派生标签（近三年 / X0年代 / 更早），按实际年份折算是否可选
    years = {int(k): n for k, n in counters["fyears"].items() if k.isdigit()}
    for decade in (2020, 2010, 2000, 1990, 1980):
        counters["fyears"][f"{decade // 10 % 10 * 10}年代"] = sum(
            n for y, n in years.items() if decade <= y <= decade + 9)
    counters["fyears"]["近三年"] = sum(
        n for y, n in years.items() if y >= datetime.now().year - 2)
    counters["fyears"]["更早"] = sum(n for y, n in years.items() if y < 1980)
    # 「欧美」同样是聚合口径：库里只要有这些国家的影片即可选
    counters["farea"]["欧美"] = sum(counters["farea"].get(a, 0) for a in _AREA_EUROPE)

    groups = []
    for key, label, std in FILTER_GROUPS:
        counts = counters[key]
        options = [t for t in std if counts.get(t)]
        # 站点分类之外、库里确实存在的值（如画质「其他」、标签「经典」）补在末尾；
        # 年份不补：库里每个具体年份都能成按钮的话，这一行会长到没法看
        if key != "fyears":
            options += sorted((t for t, n in counts.items() if n and t not in std),
                              key=lambda t: (-counts[t], t))[:10]
        groups.append({"key": key, "label": label, "options": options})
    result = {"groups": groups}
    _filter_options_cache[category] = (now, result)
    return result


# ---- 全量同步进度（断点续抓） ----

def set_sync_progress(source: str, section: int, page: int) -> None:
    with _LOCK:
        with _db() as conn:
            conn.execute(
                """INSERT INTO sync_state (key, last_page, updated_at) VALUES (?,?,?)
                   ON CONFLICT(key) DO UPDATE SET
                       last_page=excluded.last_page, updated_at=excluded.updated_at""",
                (f"{source}:{section}", page, _now()),
            )


def get_sync_progress(source: str) -> dict[int, int]:
    """返回 {板块代码: 已完成页码}（断点续抓用，不含 :done 完成标记）"""
    with _db() as conn:
        rows = conn.execute(
            "SELECT key, last_page FROM sync_state WHERE key LIKE ? AND key NOT LIKE ?",
            (f"{source}:%", f"{source}:%:done"),
        ).fetchall()
    out: dict[int, int] = {}
    for r in rows:
        try:
            out[int(r["key"].split(":")[1])] = r["last_page"]
        except (IndexError, ValueError):
            continue
    return out


def clear_sync_progress(source: str, section: int) -> None:
    """删除某板块的断点（全量自然完成后调用，下次运行转增量模式）"""
    with _LOCK:
        with _db() as conn:
            conn.execute("DELETE FROM sync_state WHERE key = ?", (f"{source}:{section}",))


def set_sync_done(source: str, section: int) -> None:
    """标记某板块已完成全量同步（下次运行自动走增量更新）"""
    with _LOCK:
        with _db() as conn:
            conn.execute(
                """INSERT INTO sync_state (key, last_page, updated_at) VALUES (?,?,?)
                   ON CONFLICT(key) DO UPDATE SET updated_at=excluded.updated_at""",
                (f"{source}:{section}:done", 0, _now()),
            )


def get_sync_done(source: str) -> list[int]:
    """返回已完成全量同步的板块代码列表"""
    with _db() as conn:
        rows = conn.execute(
            "SELECT key FROM sync_state WHERE key LIKE ?", (f"{source}:%:done",)
        ).fetchall()
    out = []
    for r in rows:
        try:
            out.append(int(r["key"].split(":")[1]))
        except (IndexError, ValueError):
            continue
    return sorted(out)


# ---- 通用配置（键值对，供网页 UI 读写定时任务等设置） ----

def get_setting(key: str, default: str = "") -> str:
    with _db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def backup_to(target: Path) -> None:
    """把整个库复制到 target（VACUUM INTO）。

    生成的是紧凑副本（等价于压缩 + 去碎片），且是一次只读快照，
    可在服务运行时执行，不影响并发读写。
    """
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    # VACUUM 不能在事务内执行，因此用自动提交（isolation_level=None）连接
    conn = sqlite3.connect(str(_db_path()), timeout=60, isolation_level=None)
    try:
        conn.execute("VACUUM INTO ?", (str(target),))
    finally:
        conn.close()


def set_setting(key: str, value: str) -> None:
    with _LOCK:
        with _db() as conn:
            conn.execute(
                """INSERT INTO settings (key, value, updated_at) VALUES (?,?,?)
                   ON CONFLICT(key) DO UPDATE SET
                       value=excluded.value, updated_at=excluded.updated_at""",
                (key, value, _now()),
            )
