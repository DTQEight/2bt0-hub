"""影片详情批量拉取：把种子里出现的影片逐个查站点 getVideoDetail 并写入 movies 表。

站点没有批量查详情的接口，只能按影片 id 逐个请求（实测单次约 0.3 秒），
所以用 4 线程并发、后台运行、可随时停止，进度实时上报。

顺带把海报图从图床下载到 DATA_DIR/posters（见 posters.py），
由 /posters/{文件名} 本地提供，不再依赖外部图床。

前提：magnets 表已有 movie_id（全量同步时写入）；否则没有可拉取的影片。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from db import (invalidate_movie_stats, movie_stats, pending_movie_ids,
                upsert_movies)
from posters import ensure as download_poster
from sources.bt0 import SECTIONS, fetch_video_detail

logger = logging.getLogger("resource-hub.movies")

WORKERS = 4
# 连续失败这么多次即中止（通常是站点异常或网络中断，继续跑没有意义）
MAX_ERR_STREAK = 30
# 攒够这么多条再写一次库（太少会让写入事务成为瓶颈）
BATCH_SIZE = 50
# 速度/ETA 至少累计这么多秒才计算，避免起步阶段抖动
MIN_WINDOW = 30


class MovieDetailManager:
    """单实例后台任务管理器（start / stop / status）"""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._samples: deque = deque(maxlen=400)  # (monotonic, done) 速度采样
        self.state = {
            "running": False,
            "section": 0,     # 本次拉取的板块（1=电影 2=电视剧），0=全部
            "done": 0,        # 本次已处理（含失败）
            "total": 0,       # 本次待处理总数
            "failed": 0,
            "message": "",
            "speed": 0.0,     # 部/分钟
            "eta_seconds": None,
        }

    # ---- 对外接口 ----

    def start(self, section: int | None = None) -> None:
        """启动拉取。section 为 1/2 时只拉该板块的影片，None 时拉全部板块。"""
        if self.state["running"]:
            raise RuntimeError("影片详情拉取已在进行中，请先停止")
        if section and section not in SECTIONS:
            raise ValueError(f"无效板块 {section}，仅支持: {SECTIONS}")
        category = SECTIONS.get(section, "") if section else ""
        pending = pending_movie_ids(category)
        if not pending:
            if movie_stats(category)["wanted"] == 0:
                raise ValueError(f"库里还没有{category or '影片'} id，请先跑一次全量同步")
            raise ValueError(f"{category or '影片'}详情都已入库，无需拉取")
        self._stop.clear()
        self._samples.clear()
        self.state.update(running=True, section=section or 0, done=0, total=len(pending),
                          failed=0, message="", speed=0.0, eta_seconds=None)
        self._thread = threading.Thread(target=self._run, args=(pending,), daemon=True)
        self._thread.start()
        logger.info("影片详情拉取启动：%s待拉取 %d 部，并发 %d",
                    f"{category} " if category else "", len(pending), WORKERS)

    def stop(self) -> None:
        if self.state["running"]:
            logger.info("收到停止指令，影片详情拉取已完成 %d/%d 部",
                        self.state["done"], self.state["total"])
        self._stop.set()

    def status(self) -> dict:
        s = dict(self.state)
        s.update(movie_stats())
        s["section_label"] = SECTIONS.get(s["section"], "")
        # 各板块的详情进度，供电影/电视剧卡片各自显示
        s["sections"] = {str(sec): movie_stats(cat) for sec, cat in SECTIONS.items()}
        if s["running"] and len(self._samples) >= 2:
            (t0, d0), (t1, d1) = self._samples[0], self._samples[-1]
            dt = t1 - t0
            if dt >= MIN_WINDOW and d1 > d0:
                s["speed"] = round((d1 - d0) / (dt / 60), 1)
                if s["speed"] > 0 and s["total"] > d1:
                    s["eta_seconds"] = round((s["total"] - d1) / s["speed"] * 60)
        return s

    # ---- 内部实现 ----

    @staticmethod
    def _fetch_one(idcode: str) -> dict | None:
        """抓一部影片详情 + 顺手把海报存到本地；详情失败返回 None（只记告警，不中断整体）"""
        try:
            detail = fetch_video_detail(idcode)
        except Exception as exc:
            logger.warning("影片 %s 详情拉取失败: %s", idcode, exc)
            return None
        # 海报本地化：失败不影响详情入库（留空路径，页面回落到图床原地址）
        try:
            detail["poster_path"] = download_poster(idcode, detail.get("image", ""))
        except Exception:
            logger.warning("影片 %s 海报本地化异常", idcode, exc_info=True)
            detail["poster_path"] = ""
        return detail

    def _run(self, pending: list[str]) -> None:
        started = time.monotonic()
        err_streak = 0
        failed_ids: list[str] = []  # 详情失败的影片 id，跑完统一补抓一轮
        # 详情成功但海报没存下来的 id：主循环和失败补抓都可能记入，
        # 用 set 去重，否则海报补抓轮会重复请求、仍缺统计也会偏大
        poster_ids: set[str] = set()
        poster_missing = 0          # 补抓后仍缺的海报数（用于收尾提示）
        batch: list[dict] = []
        aborted = ""
        try:
            with ThreadPoolExecutor(max_workers=WORKERS) as ex:
                for i in range(0, len(pending), WORKERS):
                    if self._stop.is_set():
                        break
                    futures = [ex.submit(self._fetch_one, m)
                               for m in pending[i:i + WORKERS]]
                    for mid, fut in zip(pending[i:i + WORKERS], futures):
                        self.state["done"] += 1
                        res = fut.result()
                        if res is None:
                            err_streak += 1
                            self.state["failed"] += 1
                            failed_ids.append(mid)
                        else:
                            err_streak = 0
                            batch.append(res)
                            # 详情成功但海报没下来（图床限流/TLS 被掐断），记下来跑完补
                            if res.get("image") and not res.get("poster_path"):
                                poster_ids.add(mid)
                    if len(batch) >= BATCH_SIZE:
                        upsert_movies(batch)
                        batch.clear()
                    self._samples.append((time.monotonic(), self.state["done"]))
                    if self.state["done"] % 1000 < WORKERS:
                        logger.info("影片详情已拉取 %d/%d 部（失败 %d）",
                                    self.state["done"], self.state["total"],
                                    self.state["failed"])
                    if err_streak >= MAX_ERR_STREAK:
                        aborted = f"连续失败 {err_streak} 次，已中止"
                        logger.warning("影片详情拉取连续失败 %d 次，中止（已完成 %d 部）",
                                       err_streak, self.state["done"])
                        break
            # 正常跑完后补抓一轮失败影片（站点偶发鉴权/限流抖动，隔几秒重试通常能过）
            if not aborted and not self._stop.is_set() and failed_ids:
                time.sleep(3)
                logger.info("补抓失败影片 %d 部", len(failed_ids))
                recovered = 0
                for mid in failed_ids:
                    if self._stop.is_set():
                        break
                    res = self._fetch_one(mid)
                    if res is not None:
                        recovered += 1
                        self.state["failed"] -= 1
                        batch.append(res)
                        if res.get("image") and not res.get("poster_path"):
                            poster_ids.add(mid)
                if recovered:
                    logger.info("补抓成功 %d/%d 部，仍失败 %d 部",
                                recovered, len(failed_ids), self.state["failed"])
            # 海报补抓：详情拿到了但海报没存下来的，串行再试一轮。图床对 4 线程并发
            # 敏感（实测单张约 2.2 秒，并发时常直接掐断 TLS），这里退回单线程且失败
            # 即累加，连续失败说明是图床在系统性拦截，停止空耗。
            if not aborted and not self._stop.is_set() and poster_ids:
                time.sleep(3)
                logger.info("补抓缺失海报 %d 张（串行，避开图床并发限流）", len(poster_ids))
                got = pstreak = 0
                for mid in poster_ids:
                    if self._stop.is_set() or pstreak >= MAX_ERR_STREAK:
                        break
                    res = self._fetch_one(mid)
                    if res is not None and res.get("poster_path"):
                        got += 1
                        pstreak = 0
                        batch.append(res)
                    else:
                        pstreak += 1
                poster_missing = len(poster_ids) - got
                logger.info("海报补抓完成：成功 %d 张，仍缺 %d 张", got, poster_missing)
        except Exception as exc:  # 兜底：任何异常都不能让线程僵死在 running 状态
            aborted = f"异常终止: {exc}"
            logger.exception("影片详情拉取异常终止")
        finally:
            if batch:
                try:
                    upsert_movies(batch)
                except Exception:
                    logger.exception("影片详情收尾入库失败")
            invalidate_movie_stats()  # 让页面立刻看到最新的已入库/待拉取数字
            self.state["running"] = False
            if self._stop.is_set():
                self.state["message"] = (self.state["message"]
                                         or f"已手动停止（本次完成 {self.state['done']} 部）")
                logger.info("影片详情拉取已停止：本次完成 %d/%d 部",
                            self.state["done"], self.state["total"])
            elif aborted:
                self.state["message"] = f"{aborted}（本次完成 {self.state['done']} 部）"
            else:
                msg = (f"拉取完成：共 {self.state['done']} 部"
                       f"（失败 {self.state['failed']}）")
                if poster_missing:
                    msg += f"；海报仍缺 {poster_missing} 张"
                self.state["message"] = msg
                logger.info("影片详情拉取完成：共 %d 部，失败 %d 部，海报仍缺 %d 张",
                            self.state["done"], self.state["failed"], poster_missing)
            self._notify_wecom(started, poster_missing, aborted)

    def _notify_wecom(self, started: float, poster_missing: int,
                      aborted: str) -> None:
        if self.state["done"] <= 0:
            return
        try:
            import wecom
            if not wecom.is_configured():
                return
            if self._stop.is_set():
                head = "影片详情已停止"
            elif aborted:
                head = "影片详情中断"
            else:
                head = "影片详情完成"
            secs = int(time.monotonic() - started)
            dur = f"{secs // 60} 分 {secs % 60} 秒" if secs >= 60 else f"{secs} 秒"
            done = self.state["done"]
            failed = self.state["failed"]
            lines = [
                f"【2bt0 {head}】{SECTIONS.get(self.state['section'], '全部板块')}",
                f"本次拉取：{done} 部",
                f"成功：{max(0, done - failed)} 部",
                f"失败：{failed} 部",
                f"海报缺失：{poster_missing} 张",
                f"耗时：{dur}",
            ]
            if self.state.get("message"):
                lines.append(f"说明：{self.state['message']}")
            wecom.send_text("\n".join(lines))
        except Exception:
            logger.exception("企微影片详情结果推送失败（不影响详情任务）")


movie_detail_manager = MovieDetailManager()
