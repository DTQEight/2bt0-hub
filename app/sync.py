"""后台全量同步：把 2bt0 电影 / 电视剧种子列表全部分页抓进本地数据库。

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

from db import (_hash_of, blank_movie_id_count, clear_sync_progress,
                ensure_movie_refs, forum_magnet_for_title,
                get_sync_done, get_sync_progress, get_stats,
                magnet_map_for_entries, set_sync_done, set_sync_progress,
                upsert_items)
from movies import movie_detail_manager
from sources.bt0 import (BASE, SECTIONS, SourceError, ViewGateRequired, api_get,
                         gate_captcha, get_access_token, magnet_by_view, movie_ref)

logger = logging.getLogger("resource-hub.sync")

# 增量更新模式：连续 N 页全部已存在（无新资源）即判定已追平，提前结束
EARLY_STOP_PAGES = 10
# 一页里至少这么多条 movie_id 为空，才当作"待修复页"继续跑。
# 站点改字段（aurl1 → mv）期间入库的页几乎整页空白；零星的个别空值
# （片子被删/字段缺失）不该把增量拖到几千页，故设阈值
REPAIR_MIN_BLANK = 5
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
        self._auto_details = True  # 增量结束后是否自动跟进拉影片详情
        # 过验证码会把一次同步拆成多段（每段都重新 start()，state 会重置）。
        # 这里单独记"本轮"累计，续抓时不清零，推送里才能报出真实总数。
        self._session = {"section": 0, "new": 0, "started": time.monotonic()}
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
            "needs_verify": False,  # 撞上图形验证码，等人工过验证
            "gate_page": None,      # 撞验证码时正在抓的页，验证通过后从这页续抓
            "gate_key": "",         # 待验证的验证码 key（企业微信回传字母/数字时用）
            "manual_gate_section": None,  # 手动推送验证码时的板块，验证后自动起增量
        }

    # ---- 对外接口 ----

    def start(self, section: int, start_page: int | None = None,
              workers: int = 4, mode: str | None = None,
              auto_details: bool = True) -> None:
        """启动同步。

        start_page 不传时自动选择：有断点 → 断点续抓；已全量完成 → 增量更新；
        否则 → 全量抓取。mode 可显式指定：
        - "full"   全量（有断点则自动继续）
        - "update" 增量更新（要求该板块已完成全量同步）

        auto_details：同步结束后是否自动跟进本板块的影片详情。定时任务与手动
        同步都走这条路径；传 False 可关掉（例如外层已自行安排拉详情）。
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
        self._auto_details = auto_details
        # 同一板块、上一段是暂停等验证码 → 视为同一轮续抓，保留累计值；
        # 否则（换板块 / 手动重开 / 超过 30 分钟）重新开始计一轮
        carry = (self.state.get("needs_verify")
                 and self.state.get("section") == section
                 and time.monotonic() - self._session["started"] < 1800)
        if not carry:
            self._session = {"section": section, "new": 0,
                             "started": time.monotonic()}
        self.state.update(
            running=True, section=section, mode=mode,
            page=page, fetched=0, message="",
            total_pages=0, speed_ppm=0.0, eta_seconds=None,
            needs_verify=False, gate_page=None, gate_key="",
            manual_gate_section=None,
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
        s.pop("gate_key", None)  # 一次性验证码 key，不向前端暴露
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
        new_total = 0        # 本段入库的新磁力条数（过验证码会分成多段）
        repaired_total = 0   # 本次补全 movie_id 的条数（旧字段解析遗留的空值）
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
                        new_count, repaired, detail_new = self._save(section, p, rows, mode)
                        new_total += max(0, new_count)
                        repaired_total += repaired
                        detail_total += detail_new
                        # 增量模式：连续 EARLY_STOP_PAGES 页既无新资源、也没有
                        # 待修复的 movie_id → 已追平。待修复页也算进展，否则
                        # 站点改字段后增量会在第 10 页就收工，后面的空值永远补不上
                        if mode == "update":
                            if new_count < 0:
                                # 入库失败不是"这页没有新资源"，不能计入提前
                                # 结束的连续计数，否则连续失败十页会误报"已是最新"
                                continue
                            if new_count > 0 or repaired >= REPAIR_MIN_BLANK or detail_new > 0:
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
                    new_total += max(0, self._save(section, p, rows, mode,
                                                   write_progress=False)[0])
                if mode != "update":
                    set_sync_progress("bt0", section, top)
                    self.state["page"] = top
                if still_failed:
                    preview = ", ".join(str(p) for p in still_failed[:8])
                    logger.warning("%s 补抓后仍失败 %d 页：%s%s", label,
                                   len(still_failed), preview,
                                   "…" if len(still_failed) > 8 else "")
        except ViewGateRequired as exc:
            # 匿名查看磁力额度用完：保留断点，人工过验证码后重跑即可续抓
            gp = self.state.get("gate_page")
            self.state["needs_verify"] = True
            self.state["message"] = f"需要图形验证码（已到第 {gp or self.state['page']} 页）"
            logger.warning("%s 同步暂停：%s。在网页「同步」页完成验证后会自动从第 %s 页续抓",
                           label, exc, gp or self.state["page"])
            self._push_gate_to_wecom(label, gp or self.state["page"])
        except Exception as exc:  # 兜底：任何异常都不能让线程僵死在 running 状态
            self.state["message"] = f"同步异常终止: {exc}"
            logger.exception("%s 同步异常终止", label)
        finally:
            self.state["running"] = False
            # 本轮累计（含过验证码的前几段）；本段新增只在日志里体现
            session_total = self._session["new"] + max(0, new_total)
            if self._stop.is_set():
                if not self.state["message"]:
                    self.state["message"] = "已手动停止（断点已保存）"
                logger.info("同步停止：%s，已完成到第 %d 页，可断点续抓",
                            label, self.state["page"])
            elif early_stopped:
                bits = [f"本轮新增 {session_total} 条磁力"] if session_total else []
                if repaired_total:
                    bits.append(f"补全影片关联 {repaired_total} 条")
                if detail_total:
                    bits.append(f"新登记 {detail_total} 部待拉详情")
                self.state["message"] = ("已是最新：" + "，".join(bits)) if bits \
                    else "已是最新，无新增资源"
                logger.info("%s 增量更新完成：本轮新增 %d 条磁力（本段 %d 条）、"
                            "补全影片关联 %d 条、新登记待拉详情 %d 部，"
                            "连续 %d 页无进展，提前结束",
                            label, session_total, new_total, repaired_total,
                            detail_total, EARLY_STOP_PAGES)
            elif natural_end:
                # 确认抓到板块真正末页：标记完成并清除断点，下次运行自动转增量更新
                set_sync_done("bt0", section)
                clear_sync_progress("bt0", section)
                # 增量模式走到末页只是"扫了一遍"，不代表全量抓完，别报"全量完成"
                self.state["message"] = ("已到站点列表上限（第 %d 页 / 400 条），本轮新增 %d 条"
                                         % (self.state["page"], session_total)
                                         if mode == "update" else "全量同步完成")
                logger.info("%s %s：抓到第 %d 页，本次共 %d 条",
                            label, "增量扫描完成" if mode == "update" else "全量同步完成",
                            self.state["page"], self.state["fetched"])
            elif self.state.get("needs_verify"):
                # 撞验证码不属于异常：保留 gate_page，验证通过后从那一页续抓
                logger.warning("%s 同步已暂停在第 %d 页，等待图形验证码",
                               label, self.state.get("gate_page") or self.state["page"])
            else:
                # 网络异常 / 连续失败 / 未知异常终止：保留断点，绝不标记完成
                logger.warning("%s 同步未完成即终止（断点已保留在第 %d 页）：%s",
                               label, self.state["page"], self.state["message"] or "未知原因")
            if still_failed:
                preview = ", ".join(str(p) for p in still_failed[:8]) + \
                    ("…" if len(still_failed) > 8 else "")
                self.state["message"] = ((self.state["message"] or "同步结束")
                                         + f"；{len(still_failed)} 页补抓后仍失败（{preview}）")
            # 企微推送同步结果（未配置企微时静默跳过；撞验证码时不重复推送）
            if not self.state.get("needs_verify"):
                self._notify_wecom(label, mode, new_total, still_failed,
                                   early_stopped or natural_end)
            self._session["new"] = session_total
            # 同步结束后自动跟进本板块的影片详情（海报/年份/评分，供海报墙显示）
            # 详情是独立后台任务，这里只负责启动、不等它跑完（顶栏会接着显示详情进度）
            if self._auto_details and not self._stop.is_set():
                self._fetch_new_movie_details()

    def _notify_wecom(self, label: str, mode: str, new_total: int,
                      still_failed: list[int], finished: bool) -> None:
        """同步结束时把结果推到企业微信（未配置时静默跳过）。

        finished=True 表示自然收尾（增量追平或全量到末页），否则是被手动
        停止/网络异常中断，会注明断点页，方便第二天接着跑。
        新增数用「本轮」累计值：过验证码会把一次同步拆成多段，只看最后
        一段会把 241 条报成 21 条。
        """
        try:
            import wecom
            if not wecom.is_configured():
                return
            session_new = self._session["new"] + max(0, new_total)
            secs = int(time.monotonic() - self._session["started"])
            dur = f"{secs // 60} 分 {secs % 60} 秒" if secs >= 60 else f"{secs} 秒"
            if finished:
                head = "同步完成"
            elif self._stop.is_set():
                head = "同步已停止"
            else:
                head = "同步中断"
            lines = [
                f"【2bt0 {head}】{label}",
                f"模式：{MODE_LABELS.get(mode, mode)}",
                f"进度：第 {self.state['page']} 页",
                f"本轮新增磁力：{session_new} 条"
                + (f"（本段 {new_total} 条磁力）" if session_new != max(0, new_total) else ""),
            ]
            if self.state["section"] == 1:
                lines.append("磁力来源：115 论坛库优先")
            else:
                lines.append("磁力接口：留空（仅同步详情）")
            if still_failed:
                lines.append(f"失败页：{len(still_failed)} 页（再跑一次增量可补）")
            lines.append(f"耗时：{dur}")
            try:
                from db import get_stats
                lines.append(f"库内共 {get_stats()['total']} 条")
            except Exception:
                pass
            if self.state.get("message"):
                lines.append(f"说明：{self.state['message']}")
            wecom.send_text("\n".join(lines))
        except Exception:
            logger.exception("企微同步结果推送失败（不影响同步）")

    def _fetch_new_movie_details(self) -> None:
        """同步结束后自动拉取本板块的新增影片详情。

        只处理待拉取队列（种子里出现过、movies 表还没有的影片），
        老片不会重复请求；失败只记日志，不影响同步结果。
        """
        if movie_detail_manager.state["running"]:
            logger.info("影片详情：已有任务在进行，跳过自动拉取（下次同步会继续）")
            return
        try:
            movie_detail_manager.start(self.state["section"])
        except (ValueError, RuntimeError) as exc:
            logger.info("影片详情：无需拉取（%s）", exc)

    def _push_gate_to_wecom(self, label: str, page: int) -> None:
        """把当前图形验证码推送到企业微信（后台线程，不阻塞同步收尾）。

        企业微信里回复的数字由 /wechat/callback 接住，校验通过后自动续抓。
        未配置企业微信时直接跳过，仍可在网页「同步」页手动过验证。
        """
        def work() -> None:
            try:
                import wecom
                if not wecom.is_configured():
                    return
                cap = gate_captcha()
                key = cap.get("key") or ""
                if not key:
                    logger.warning("验证码获取失败（key 为空），未能推送到企业微信")
                    return
                self.state["gate_key"] = key
                ok, msg = wecom.notify_captcha(label, page, cap)
                if ok:
                    logger.info("验证码已推送到企业微信，等待在企微里回复数字")
                else:
                    logger.warning("企业微信验证码推送失败：%s", msg)
            except Exception:
                logger.exception("企业微信验证码推送异常（不影响网页手动过验证）")

        threading.Thread(target=work, name="wecom-gate", daemon=True).start()

    def _save(self, sc: int, page: int, rows: list[dict], mode: str,
              write_progress: bool = True) -> tuple[int, int, int]:
        """入库一页，返回 (新增磁力, 补全关联, 新登记待拉详情)；新增为 -1 表示失败"""
        label = SECTIONS[sc]
        detail_new = 0
        if sc == 2:
            try:
                detail_new = ensure_movie_refs([movie_ref(r) for r in rows], "2")
            except Exception as exc:
                self.state["message"] = f"第 {page} 页电视剧详情登记失败: {exc}"
                logger.exception("%s 第 %d 页电视剧详情登记失败", label, page)
                return -1, 0, 0
        # 站点列表不再带磁力，每行要单独请求一次（50 次/验证码），
        # 已入库的直接复用库里的磁力，额度全留给新资源。
        # 按「标题 + 详情页」匹配：同名不同版本（全库 1.4 万个标题有多条磁力）
        # 只按标题会漏掉新版本；按日期匹配则因相对时间永远落空。
        known, known_title = magnet_map_for_entries(
            [(r.get("zname") or r.get("title") or "",
              BASE + r["aurl"] if r.get("aurl") else "") for r in rows],
            category=label)
        items = []
        # 电影：站点 2026-11 中旬起匿名取不到磁力（「请登录并开通VIP」），
        # 改从 115transfer 论坛库按发布名前缀匹配；配了登录 Token 才回退站点
        # 接口。电视剧暂不调用磁力接口，列表和详情独立同步。
        use_forum = sc == 1
        api_ok = use_forum and bool(get_access_token())
        api_blocked = False  # 站点拒绝一次后本次运行不再逐条空耗请求
        missing = 0
        try:
            for r in rows:
                raw_title = (r.get("zname") or "").strip()
                title = raw_title or r.get("title") or ""
                url = BASE + r["aurl"] if r.get("aurl") else ""
                magnet = (r.get("zlink") or "").strip()
                if not magnet.startswith("magnet:"):
                    magnet = (known.get((title, url))
                              or (known_title.get(title) if not url else ""))
                    # 只拿完整发布名去论坛匹配：干净片名前缀会命中任意版本
                    if not magnet and use_forum and raw_title:
                        magnet = forum_magnet_for_title(raw_title)
                    if not magnet and api_ok and not api_blocked:
                        try:
                            magnet = magnet_by_view(str(r.get("id") or ""))
                        except ViewGateRequired:
                            raise
                        except SourceError as exc:
                            if not use_forum:
                                raise
                            api_blocked = True
                            logger.warning("2bt0 取磁力失败（%s），本次电影同步"
                                           "后续改用论坛磁力/跳过", exc)
                if not magnet:
                    missing += 1
                    continue
                items.append({
                    "magnet": magnet,
                    "title": title,
                    "size": r.get("zsize") or "",
                    "published_at": r.get("eztime") or "",
                    "category": label,
                    "detail_url": BASE + r["aurl"] if r.get("aurl") else "",
                    "extra": movie_ref(r),
                })
        except ViewGateRequired:
            # 额度刚好在本页用完：已经花额度取到的部分先入库，
            # 不然这几十次查看就白费了；页码记下来，验证后从这页续抓
            self.state["gate_page"] = page
            if items:
                try:
                    upsert_items("bt0", items)
                    self.state["page"] = page
                except Exception:
                    logger.exception("%s 第 %d 页部分入库失败", label, page)
            raise
        repaired = 0
        if mode == "update" and items:
            repaired = blank_movie_id_count([_hash_of(i["magnet"]) for i in items])
        try:
            new_count = upsert_items("bt0", items)
        except Exception as exc:
            self.state["message"] = f"第 {page} 页入库失败: {exc}"
            logger.exception("%s 第 %d 页入库失败", label, page)
            return -1, 0, detail_new
        self.state["page"] = page
        self.state["fetched"] += len(rows)
        self._samples.append((time.monotonic(), page))  # 速度采样
        # 增量模式不记断点（重跑很快，且断点会干扰续抓语义）；
        # write_progress=False 供失败页补抓用：补抓页码比断点小，写下去一旦
        # 中途崩溃/重启，断点回退会让重启后大面积重抓
        if mode != "update" and write_progress:
            set_sync_progress("bt0", sc, page)
        if page % 10 == 0 or len(rows) < 20 or mode == "update":
            # 增量模式逐页打印：页数少，而且用户需要看到"确实过了这一页"，
            # 否则 4 并发一次性拉完后只在第 10/20 页各打一行，看起来像跳页
            extra = f"，新增 {new_count}" if mode == "update" else ""
            if sc == 2:
                extra += f"，新登记待拉详情 {detail_new} 部"
                if missing:
                    extra += f"，{missing} 条磁力接口留空"
            elif missing:
                extra += f"，{missing} 条无磁力来源（论坛未收录且未配站点 Token）"
            logger.info("%s 第 %d 页完成，本次已抓 %d 条%s", label, page,
                        self.state["fetched"], extra)
        return new_count, repaired, detail_new


sync_manager = SyncManager()
