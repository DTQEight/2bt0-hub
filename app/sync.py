"""后台全量同步：把 2bt0 电影 / 电视剧资源引用全部分页抓进本地数据库。

- 一次同步一个板块（电影或电视剧），并发抓取（默认 4 线程）
- 三种运行模式（启动时自动选择，无需手动指定）：
  * full   全量抓取：从第 1 页抓到末尾，逐页记录断点
  * resume 断点续抓：上次中断（手动停止/容器重启/异常）后，从断点页继续
  * update 增量更新：全量完成后再次运行，从第 1 页重抓，
    连续 10 页全部已入库（无新资源）即提前结束，通常几十秒完成
- 末尾判定（该站 total 字段恒 400 不可信，且存在中途短页/空页）：
  * 短页（不满 20 条）不视为末尾，正常入库继续
  * 连续 2 个空页后，向 +1/+5/+20/+100 页探查，全部为空才判定到头
- 关键节点写 app.log，可在前端"日志"页实时查看
- 单页失败自动重试（api_get 内 2 次）后仍失败不中断整体，先记账；
  主循环结束后把失败页统一补抓一轮（批内失败页会被后面的成功页
  把断点"顶过去"，不补抓就永久漏页），补抓仍失败的写进结束消息
- 连续 12 页失败才终止（避免站点长时间故障导致无限循环）
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from db import (clear_sync_progress, ensure_movie_refs, get_sync_done,
                get_sync_progress, get_stats, set_sync_done, set_sync_progress,
                upsert_refs)
from sources.bt0 import BASE, SECTIONS, api_get, movie_ref

logger = logging.getLogger("resource-hub.sync")

# 增量更新模式：连续 N 页全部已存在（无新资源）即判定已追平，提前结束
EARLY_STOP_PAGES = 10
# 连续 N 页请求失败（已含 api_get 内部重试）才终止同步
MAX_ERR_STREAK = 12

MODE_LABELS = {"full": "全量抓取", "resume": "断点续抓", "update": "增量更新"}


def _fetch_page(sc: int, page: int):
    """抓单页原始数据，返回 (rows, err)"""
    try:
        rows = api_get("getTList", {"sc": sc, "page": page}).get("list") or []
        return rows, None
    except Exception as exc:
        return [], str(exc)


def _really_end(sc: int, page: int) -> bool:
    """连续空页后向远处探查，全部为空才确认板块结束（防中途数据空洞）"""
    for gap in (1, 5, 20, 100):
        rows, err = _fetch_page(sc, page + gap)
        if rows or err:  # 远处有数据，或网络异常无法确认 → 不结束
            return False
    return True


def _probe_total_pages(sc: int, stop: threading.Event) -> int:
    """二分探测板块末页（约 18 个请求，用于进度百分比和 ETA 估算）。

    探测值是当下快照，站点更新后会缓慢增长；ETA 仅作估算。
    """
    def has(page: int) -> bool:
        if stop.is_set():
            return True  # 让循环尽快收敛退出
        rows, _ = _fetch_page(sc, page)
        return bool(rows)

    if not has(1):
        return 0
    lo, hi = 1, 400000
    while lo < hi and not stop.is_set():
        mid = (lo + hi + 1) // 2
        if has(mid):
            lo = mid
        else:
            hi = mid - 1
    return lo


class SyncManager:
    """单实例后台同步管理器（start / stop / status）"""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._samples: deque = deque(maxlen=150)  # (monotonic, page) 速度采样
        self.state = {
            "running": False,
            "source": "bt0",
            "section": 0,
            "page": 0,
            "fetched": 0,  # 本次同步累计抓取条数
            "message": "",
            "mode": "",  # full / resume / update
            "total_pages": 0,  # 本次探测的板块末页（0=未知）
            "speed_ppm": 0.0,  # 页/分钟
            "eta_seconds": None,
            "new_refs": 0,
            "new_details": 0,
        }

    # ---- 对外接口 ----

    def start(self, section: int, start_page: int | None = None,
              workers: int = 4, mode: str | None = None) -> None:
        """启动同步。

        start_page 不传时自动选择：有断点 → 断点续抓；已全量完成 → 增量更新；
        否则 → 全量抓取。mode 可显式指定：
        - "full"   全量（有断点则自动继续）
        - "update" 增量更新（要求该板块已完成全量同步）
        """
        if self.state["running"]:
            raise RuntimeError("同步已在进行中，请先停止")
        if section not in SECTIONS:
            raise ValueError(f"无效板块 {section}，仅支持: {SECTIONS}")
        done = get_sync_done("bt0")
        if mode == "update" and section not in done:
            raise ValueError("该板块尚未完成全量同步，请先执行全量同步")
        if start_page is not None and mode == "update":
            # 增量模式也能指定起始页：撞验证码暂停后，验证通过直接从那一页续抓，
            # 不必总是从第 1 页重扫（虽然已入库的不消耗额度，但白跑一遍很慢）
            page = max(1, start_page)
        elif start_page is not None:
            auto_mode, page = "full", max(1, start_page)
        else:
            progress = get_sync_progress("bt0")
            if section in progress:
                auto_mode, page = "resume", progress[section] + 1
            elif section in done:
                auto_mode, page = "update", 1
            else:
                auto_mode, page = "full", 1
        mode = mode if mode in MODE_LABELS else auto_mode
        self._stop.clear()
        self._samples.clear()
        self.state.update(
            running=True, section=section, mode=mode,
            page=page, fetched=0, message="",
            total_pages=0, speed_ppm=0.0, eta_seconds=None,
            new_refs=0, new_details=0,
        )
        self._thread = threading.Thread(
            target=self._run, args=(section, page, workers, mode), daemon=True)
        self._thread.start()
        logger.info("同步启动：%s（板块 %d），%s，从第 %d 页开始，并发 %d",
                    SECTIONS[section], section, MODE_LABELS[mode], page, workers)

    def stop(self) -> None:
        if self.state["running"]:
            logger.info("收到停止指令，当前 %s 第 %d 页（断点已保存，可续抓）",
                        SECTIONS.get(self.state["section"], "?"), self.state["page"])
        self._stop.set()

    def status(self) -> dict:
        s = dict(self.state)
        s["section_label"] = SECTIONS.get(s["section"], "")
        s["progress"] = {str(k): v for k, v in get_sync_progress("bt0").items()}
        s["done"] = get_sync_done("bt0")
        # 速度 / ETA（至少 30 秒采样窗口才计算，避免起步阶段抖动）
        if s["running"] and len(self._samples) >= 2:
            (t0, p0), (t1, p1) = self._samples[0], self._samples[-1]
            dt = t1 - t0
            if dt >= 30 and p1 > p0:
                s["speed_ppm"] = round((p1 - p0) / (dt / 60), 1)
                if s["speed_ppm"] > 0 and s["total_pages"] > p1:
                    s["eta_seconds"] = round(
                        (s["total_pages"] - p1) / s["speed_ppm"] * 60)
        # 库统计
        stats = get_stats()
        s["db_total"] = stats["total"]
        s["by_category"] = stats["by_category"]
        s["db_size_mb"] = stats["db_size_mb"]
        s["last_seen"] = stats["last_seen"]
        return s

    # ---- 内部实现 ----

    def _run(self, section: int, start_page: int, workers: int, mode: str) -> None:
        label = SECTIONS[section]
        early_stopped = False
        natural_end = False  # 仅当确认抓到板块真正末页时为 True（防误标"已完成"）
        new_total = 0        # 本次新登记的主站资源引用
        detail_total = 0     # 本次新登记、待拉详情的影片数
        failed_pages: list[int] = []  # 主循环中抓取失败的页，结束后补抓
        still_failed: list[int] = []  # 补抓一轮后仍失败的页（写进结束消息）
        try:
            if mode != "update":
                # 先探测板块末页（进度百分比 + ETA 用），约 18 个请求
                self.state["total_pages"] = _probe_total_pages(section, self._stop)
                if self.state["total_pages"]:
                    logger.info("%s 末页探测完成：约 %d 页（含新增会略增）",
                                label, self.state["total_pages"])
            with ThreadPoolExecutor(max_workers=workers) as ex:
                page = start_page
                known_streak = 0   # 增量模式：连续无新资源的页数
                empty_streak = 0   # 连续空页数
                err_streak = 0     # 连续失败页数
                while not self._stop.is_set():
                    # 预取一批页并发抓取，按页码顺序处理
                    futures = [ex.submit(_fetch_page, section, p)
                               for p in range(page, page + workers)]
                    batch = sorted((f.result() + (p,) for f, p in
                                    zip(futures, range(page, page + workers))),
                                   key=lambda t: t[2])
                    end = False
                    for rows, err, p in batch:
                        if end or self._stop.is_set():
                            break
                        if err:
                            err_streak += 1
                            failed_pages.append(p)
                            self.state["message"] = f"第 {p} 页失败: {err[:80]}"
                            logger.warning("%s 第 %d 页抓取失败（连续第 %d 页）: %s",
                                           label, p, err_streak, err)
                            if err_streak >= MAX_ERR_STREAK:
                                end = True
                                self.state["message"] = (
                                    f"连续 {err_streak} 页失败，同步终止（断点已保存，可稍后续抓）")
                            continue
                        err_streak = 0
                        if not rows:
                            # 空页：可能是末尾，也可能是站点数据空洞，先记账继续
                            empty_streak += 1
                            if empty_streak >= 2 and _really_end(section, p):
                                end = True
                                natural_end = True
                                break
                            continue
                        empty_streak = 0
                        new_count, detail_new = self._save(section, p, rows, mode)
                        new_total += max(0, new_count)
                        detail_total += detail_new
                        # 增量模式：连续 EARLY_STOP_PAGES 页既无新资源、也没有
                        # 待修复的 movie_id → 已追平。待修复页也算进展，否则
                        # 站点改字段后增量会在第 10 页就收工，后面的空值永远补不上
                        if mode == "update":
                            if new_count < 0:
                                # 入库失败不是"这页没有新资源"，不能计入提前
                                # 结束的连续计数，否则连续失败十页会误报"已是最新"
                                continue
                            if new_count > 0 or detail_new > 0:
                                known_streak = 0
                            else:
                                known_streak += 1
                                if known_streak >= EARLY_STOP_PAGES:
                                    end = True
                                    early_stopped = True
                                    break
                    if end or self._stop.is_set():
                        break
                    page += workers
            # 失败页补抓：批内失败页会被同批/后续成功页把断点"顶过去"，
            # 不补抓就永久漏页（断点续抓只会从更靠后的页继续）。
            # 补抓期间不写断点（补抓页码更小，中途写回会让断点倒退），
            # 全部补完再把断点恢复到最高已存页
            if failed_pages and not self._stop.is_set():
                top = self.state["page"]
                logger.info("%s 补抓失败页：%s", label, failed_pages)
                for i, p in enumerate(failed_pages):
                    if self._stop.is_set():
                        still_failed.extend(failed_pages[i:])
                        break
                    rows, err = _fetch_page(section, p)
                    if err or not rows:
                        still_failed.append(p)
                        continue
                    retry_new, retry_detail = self._save(
                        section, p, rows, mode, write_progress=False)
                    new_total += max(0, retry_new)
                    detail_total += retry_detail
                if mode != "update":
                    set_sync_progress("bt0", section, top)
                    self.state["page"] = top
                if still_failed:
                    preview = ", ".join(str(p) for p in still_failed[:8])
                    logger.warning("%s 补抓后仍失败 %d 页：%s%s", label,
                                   len(still_failed), preview,
                                   "…" if len(still_failed) > 8 else "")
        except Exception as exc:  # 兜底：任何异常都不能让线程僵死在 running 状态
            self.state["message"] = f"同步异常终止: {exc}"
            logger.exception("%s 同步异常终止", label)
        finally:
            self.state["running"] = False
            self.state["new_refs"] = new_total
            self.state["new_details"] = detail_total
            if self._stop.is_set():
                if not self.state["message"]:
                    self.state["message"] = "已手动停止（断点已保存）"
                logger.info("同步停止：%s，已完成到第 %d 页，可断点续抓",
                            label, self.state["page"])
            elif early_stopped:
                bits = [f"新增资源引用 {new_total} 条"] if new_total else []
                if detail_total:
                    bits.append(f"新登记 {detail_total} 部待拉详情")
                self.state["message"] = ("已是最新：" + "，".join(bits)) if bits \
                    else "已是最新，无新增资源"
                logger.info("%s 增量更新完成：新增资源引用 %d 条、新登记待拉详情 %d 部，"
                            "连续 %d 页无进展，提前结束",
                            label, new_total, detail_total, EARLY_STOP_PAGES)
            elif natural_end:
                set_sync_done("bt0", section)
                clear_sync_progress("bt0", section)
                self.state["message"] = (
                    f"已到站点列表上限（第 {self.state['page']} 页），"
                    f"新增资源引用 {new_total} 条、待拉详情 {detail_total} 部"
                    if mode == "update" else "全量同步完成")
                logger.info("%s %s：抓到第 %d 页，新增资源引用 %d 条、待拉详情 %d 部",
                            label, "增量扫描完成" if mode == "update" else "全量同步完成",
                            self.state["page"], new_total, detail_total)
            else:
                logger.warning("%s 同步未完成即终止（断点已保留在第 %d 页）：%s",
                               label, self.state["page"], self.state["message"] or "未知原因")
            if still_failed:
                preview = ", ".join(str(p) for p in still_failed[:8]) + \
                    ("…" if len(still_failed) > 8 else "")
                self.state["message"] = ((self.state["message"] or "同步结束")
                                         + f"；{len(still_failed)} 页补抓后仍失败（{preview}）")

    def _save(self, sc: int, page: int, rows: list[dict], mode: str,
              write_progress: bool = True) -> tuple[int, int]:
        """保存主站资源引用和待拉详情，返回 (新增引用, 新登记详情)。"""
        label = SECTIONS[sc]
        refs = []
        films = []
        for row in rows:
            film = movie_ref(row)
            films.append(film)
            refs.append({
                "seed_id": str(row.get("id") or "").strip(),
                "movie_id": film["movie_id"],
                "release_title": (row.get("zname") or row.get("title") or "").strip(),
                "detail_url": BASE + row["aurl"] if row.get("aurl") else "",
                "size": row.get("zsize") or "",
                "published_at": row.get("eztime") or "",
            })
        try:
            new_refs = upsert_refs(sc, refs)
            detail_new = ensure_movie_refs(films, str(sc))
        except Exception as exc:
            self.state["message"] = f"第 {page} 页资源引用入库失败: {exc}"
            logger.exception("%s 第 %d 页资源引用入库失败", label, page)
            return -1, 0
        self.state["page"] = page
        self.state["fetched"] += len(rows)
        self._samples.append((time.monotonic(), page))
        if mode != "update" and write_progress:
            set_sync_progress("bt0", sc, page)
        if page % 10 == 0 or len(rows) < 20 or mode == "update":
            logger.info("%s 第 %d 页完成，本次已抓 %d 条，新增引用 %d，新登记详情 %d",
                        label, page, self.state["fetched"], len(rows), new_refs, detail_new)
        return new_refs, detail_new


sync_manager = SyncManager()
