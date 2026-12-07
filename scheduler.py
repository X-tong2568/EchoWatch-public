# scheduler.py
"""EchoWatch 任务调度器 —— 管理所有定时任务的并发执行"""

import asyncio
import random
import time
from datetime import datetime
from pathlib import Path

from bili_client import BiliClient
from config import Config, UpConfig
from database import Database
from email_notifier import Notifier
from logger_config import logger
from monitor_scene1 import Scene1Monitor
from monitor_scene2 import Scene2Monitor
from monitor_scene3 import Scene3Monitor
from monitor_scene4 import Scene4Monitor
from pinned_dynamic_monitor import check_pinned_dynamic, get_current_pinned_id, sync_pinned_id_to_config


class Scheduler:
    """
    统一异步调度器。

    所有任务都是 asyncio.Task，各自独立循环。
    每个循环的错误被隔离 —— 单个任务异常不影响其他任务。
    """

    def __init__(
        self,
        config: Config,
        db: Database,
        client: BiliClient,
        scene1: Scene1Monitor,
        scene2: Scene2Monitor,
        scene3: Scene3Monitor,
        scene4: Scene4Monitor,
        notifier: Notifier,
        screenshotter=None,
        archive=None,
    ):
        self.config = config
        self.db = db
        self.client = client
        self.scene1 = scene1
        self.scene2 = scene2
        self.scene3 = scene3
        self.scene4 = scene4
        self.notifier = notifier
        self.screenshotter = screenshotter  # 截图失败补截用（发送前兜底）
        self.arch = archive

        self.running = True
        self._digest_sent_today = False  # 防止同一天重复发日报
        self._tasks: list = []  # 记录所有调度任务，供 stop() 统一取消

    # ==========================================================
    # 主入口
    # ==========================================================

    async def run(self):
        """启动所有调度任务"""
        tasks = []

        if self.config.monitor.scene1_enabled:
            tasks.append(asyncio.create_task(self._scene1_discover_loop()))
            tasks.append(asyncio.create_task(self._scene1_poll_loop()))
            tasks.append(asyncio.create_task(self._scene1_hot_poll_loop()))
            tasks.append(asyncio.create_task(self._scene1_level2_poll_loop()))
            tasks.append(asyncio.create_task(self._scene1_priority_loop()))
            tasks.append(asyncio.create_task(self._scene1_relevel_loop()))
            tasks.append(asyncio.create_task(self._pinned_dynamic_check_loop()))
            tasks.append(asyncio.create_task(self._sub_comment_sweep_loop()))
            tasks.append(asyncio.create_task(self._priority_sub_batch_loop()))
            logger.info("场景一调度已启动 (发现+L1轮询+热点轮询+L2轮询+priority+重新分级+置顶检测+子评论基线扫查+子评论批量通知)")

        if self.config.monitor.scene2_enabled:
            tasks.append(asyncio.create_task(self._scene2_discover_loop()))
            tasks.append(asyncio.create_task(self._scene2_poll_loop()))
            tasks.append(asyncio.create_task(self._scene2_hot_poll_loop()))
            tasks.append(asyncio.create_task(self._scene2_level2_poll_loop()))
            tasks.append(asyncio.create_task(self._scene2_relevel_loop()))
            tasks.append(asyncio.create_task(self._scene2_batch_notify_loop()))
            logger.info("场景二调度已启动 (发现+L1轮询+热点轮询+L2轮询+重新分级+批量通知)")

        if self.config.monitor.scene3_enabled and self.config.scene3.clip_up_list:
            tasks.append(asyncio.create_task(self._scene3_discover_loop()))
            tasks.append(asyncio.create_task(self._scene3_poll_loop()))
            tasks.append(asyncio.create_task(self._scene3_hot_poll_loop()))
            tasks.append(asyncio.create_task(self._scene3_level2_poll_loop()))
            tasks.append(asyncio.create_task(self._scene3_relevel_loop()))
            tasks.append(asyncio.create_task(self._scene3_sweep_loop()))
            tasks.append(asyncio.create_task(self._scene3_batch_notify_loop()))
            logger.info("场景三调度已启动 (发现+L1轮询+热点轮询+L2轮询+重新分级+子评论基线扫查+批量通知)")

        if self.config.monitor.scene4_enabled and self.config.scene4.other_up_list:
            tasks.append(asyncio.create_task(self._scene4_discover_loop()))
            tasks.append(asyncio.create_task(self._scene4_poll_loop()))
            tasks.append(asyncio.create_task(self._scene4_hot_poll_loop()))
            tasks.append(asyncio.create_task(self._scene4_level2_poll_loop()))
            tasks.append(asyncio.create_task(self._scene4_relevel_loop()))
            tasks.append(asyncio.create_task(self._scene4_sweep_loop()))
            tasks.append(asyncio.create_task(self._scene4_batch_notify_loop()))
            logger.info("场景四调度已启动 (发现+L1轮询+热点轮询+L2轮询+重新分级+子评论基线扫查+批量通知)")

        tasks.append(asyncio.create_task(self._level_transition_loop()))
        tasks.append(asyncio.create_task(self._daily_digest_loop()))
        tasks.append(asyncio.create_task(self._immediate_notify_loop()))
        tasks.append(asyncio.create_task(self._archive_cleanup_loop()))
        tasks.append(asyncio.create_task(self._sub_cache_cleanup_loop()))
        if self.arch and self.arch.enabled:
            tasks.append(asyncio.create_task(self._archive_flush_loop()))
            logger.info("GitHub 互动归档 flush 循环已启动")
        # 注：v2.0 起截图时机改为"推送时按需补截"（_retry_screenshot_before_send），
        # 入库即截/待补截标记机制（screenshot_pending）已废弃，补截循环随之删除
        logger.info("通用调度任务已启动 (归档+日报+场景一即时通知+留档清理+子评论快照清理)")

        self._tasks = tasks
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"调度器异常: {e}")

    async def stop(self):
        """
        停止调度：置 running=False 并取消所有任务，等待其退出。
        调用方应在关闭数据库/HTTP会话之前调用，避免任务访问已关闭资源。
        """
        self.running = False
        # 退出前最后 flush 一次；失败只记日志，不阻塞关闭
        if self.arch and self.arch.enabled:
            try:
                await self.arch.flush("shutdown")
            except Exception as e:
                logger.error(f"退出前归档 flush 失败: {e}")
        for task in self._tasks:
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []

    # ==========================================================
    # 场景一 调度循环
    # ==========================================================

    async def _scene1_discover_loop(self):
        """场景一发现循环：定时发现新作品"""
        interval = self.config.intervals.discover_interval
        logger.info(f"场景一发现循环: 每 {interval}s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    await self.scene1.discover(up)
            except Exception as e:
                logger.error(f"场景一发现异常: {e}")
            await asyncio.sleep(interval)

    async def _scene1_poll_loop(self):
        """场景一轮询循环：轮询 Level 1 普通项（热点项由热点循环高频覆盖）

        固定节拍：从上一轮开始时间计算间隔，避免轮询耗时叠加到周期上
        """
        interval = self.config.intervals.level1_poll_seconds
        logger.info(f"场景一轮询循环: 每 {interval}s 执行（固定节拍）")
        next_run = time.monotonic()
        while self.running:
            try:
                for up in self.config.up_list:
                    await self.scene1.poll_all(up)
            except Exception as e:
                logger.error(f"场景一轮询异常: {e}")
            next_run += interval
            delay = next_run - time.monotonic()
            if delay < 0:
                next_run = time.monotonic()
                delay = 0
            await asyncio.sleep(delay)

    async def _scene1_hot_poll_loop(self):
        """场景一热点轮询：新帖/近期互动帖高频扫描，用于评论互动快速发现"""
        interval = self.config.intervals.hot_poll_seconds
        logger.info(f"场景一热点轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    await self.scene1.poll_hot(up)
            except Exception as e:
                logger.error(f"场景一热点轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene1_level2_poll_loop(self):
        """场景一 L2 轮询循环：轮询 Level 2 作品（24~120h，低频）"""
        interval = self.config.intervals.level2_poll_seconds
        logger.info(f"场景一 L2 轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    await self.scene1.poll_level2(up)
            except Exception as e:
                logger.error(f"场景一L2轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene1_priority_loop(self):
        """场景一 priority 高频轮询：仅轮询置顶/优先项，随机 1~5s 间隔防风控"""
        logger.info("场景一 priority 轮询: 随机 1~5s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    await self.scene1.poll_priority_only(up)
            except Exception as e:
                logger.error(f"priority轮询异常: {e}")
            await asyncio.sleep(random.uniform(1, 5))

    async def _sub_comment_sweep_loop(self):
        """
        子评论基线兜底扫查循环：不依赖主评论列表可见性，
        定期对基线表里的根评论直接用子评论 API 查 count，
        count 变大或基线过期时触发完整翻页检测（防静默漏检）。
        """
        interval = self.config.intervals.sub_sweep_interval
        logger.info(f"子评论基线扫查: 每 {interval}s 执行")
        while self.running:
            try:
                await self.scene1.sweep_sub_comment_baselines()
            except Exception as e:
                logger.error(f"子评论基线扫查异常: {e}")
            await asyncio.sleep(interval)

    async def _scene1_relevel_loop(self):
        """场景一重新分级循环：每5分钟检查活跃项年龄，触发 L1→L2→L0 流转"""
        interval = 300  # 5分钟
        logger.info(f"场景一重新分级: 每 {interval}s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    await self.scene1.recheck_all_levels(up)
            except Exception as e:
                logger.error(f"场景一重新分级异常: {e}")
            await asyncio.sleep(interval)

    async def _pinned_dynamic_check_loop(self):
        """
        置顶动态自动检测循环：定期检查 B站 置顶是否更换。

        - 发现置顶变更时：更新 DB priority 标记、发送邮件通知
        - 间隔由 config.intervals.pinned_check_interval 控制（默认1小时）
        """
        interval = self.config.intervals.pinned_check_interval
        logger.info(f"置顶动态检测: 每 {interval}s 检查")
        while self.running:
            try:
                for up in self.config.up_list:
                    result = await check_pinned_dynamic(self.client, up.uid)

                    if not result["changed"]:
                        continue

                    # ---- 置顶发生变更（仅当检测到新置顶ID时，新替旧）----
                    # 说明：check_pinned_dynamic 保证 changed=True 时 current_id 必为新置顶ID，
                    # 绝不出现"None 替换旧置顶"（space feed 置顶标签会间歇性漏检）
                    new_id = result["current_id"]
                    old_id = result["previous_id"]
                    is_new = result["is_new"]

                    # 新置顶入库：通过 detail API 获取 oid。
                    # _sync_priority_dynamics 内部会清除旧 priority 标记并立即重新分级（L1/L2 重算）
                    logger.info(
                        f"[{up.name}] 置顶变更新增: {new_id} "
                        f"({'首次' if is_new else '替换旧置顶 ' + str(old_id)})"
                    )
                    await self.scene1._sync_priority_dynamics(up)

                    # 同步写入 config.yaml（重启后兜底）
                    sync_pinned_id_to_config(up.uid, new_id)

                    # 发送置顶变更邮件通知
                    await self.notifier.send_pinned_change(
                        up.name, up.uid, new_id, old_id, is_new
                    )

            except Exception as e:
                logger.error(f"置顶动态检测异常: {e}")
            await asyncio.sleep(interval)

    # ==========================================================
    # 场景二 调度循环
    # ==========================================================

    async def _scene2_discover_loop(self):
        """场景二发现循环：定时拉取话题最新帖子"""
        interval = self.config.intervals.topic_poll_seconds
        logger.info(f"场景二发现循环: 每 {interval}s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    if up.topics:
                        await self.scene2.discover_topic_posts(up)
            except Exception as e:
                logger.error(f"场景二发现异常: {e}")
            await asyncio.sleep(interval)

    async def _scene2_poll_loop(self):
        """场景二 L1 轮询循环：轮询普通帖（热点/预测窗口项由热点循环高频覆盖）"""
        interval = self.config.intervals.level1_poll_seconds
        logger.info(f"场景二 L1 轮询: 每 {interval}s 执行（固定节拍）")
        next_run = time.monotonic()
        while self.running:
            try:
                for up in self.config.up_list:
                    if up.topics:
                        await self.scene2.poll_all(up)
            except Exception as e:
                logger.error(f"场景二L1轮询异常: {e}")
            next_run += interval
            delay = next_run - time.monotonic()
            if delay < 0:
                next_run = time.monotonic()
                delay = 0
            await asyncio.sleep(delay)

    async def _scene2_hot_poll_loop(self):
        """场景二热点轮询：新帖/预测窗口/近期互动帖高频扫描"""
        interval = self.config.intervals.hot_poll_seconds
        logger.info(f"场景二热点轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    if up.topics:
                        await self.scene2.poll_hot(up)
            except Exception as e:
                logger.error(f"场景二热点轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene2_level2_poll_loop(self):
        """场景二 L2 轮询循环：轮询 Level 2 帖子（24~120h，低频）"""
        interval = self.config.intervals.level2_poll_seconds
        logger.info(f"场景二 L2 轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    if up.topics:
                        await self.scene2.poll_level2(up)
            except Exception as e:
                logger.error(f"场景二L2轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene2_relevel_loop(self):
        """场景二重新分级循环：每5分钟检查活跃项年龄，触发 L1→L2→L0 流转"""
        interval = 300  # 5分钟
        logger.info(f"场景二重新分级: 每 {interval}s 执行")
        while self.running:
            try:
                for up in self.config.up_list:
                    if up.topics:
                        await self.scene2.recheck_all_levels(up)
            except Exception as e:
                logger.error(f"场景二重新分级异常: {e}")
            await asyncio.sleep(interval)

    # ==========================================================
    # 通用任务
    # ==========================================================

    async def _level_transition_loop(self):
        """级别升降循环：每分钟检查超时归档"""
        interval = 60
        logger.info(f"级别检查循环: 每 {interval}s 执行")
        while self.running:
            try:
                # 归档超时项
                count = await self.db.archive_stale(self.config.thresholds.archive_hours)
                if count > 0:
                    logger.info(f"归档了 {count} 条超时监测项")
            except Exception as e:
                logger.error(f"归档检查异常: {e}")
            await asyncio.sleep(interval)

    async def _daily_digest_loop(self):
        """日报循环：每天在配置时间发送汇总"""
        logger.info(f"日报调度: 每天 {self.config.notify.daily_digest_hour}:00 发送")
        while self.running:
            try:
                now = datetime.now()
                target_hour = self.config.notify.daily_digest_hour
                today_str = now.strftime("%Y-%m-%d")

                # 凌晨重置内存标记（DB 状态按日期自然重置）
                if now.hour == 0:
                    self._digest_sent_today = False

                # 在目标小时发送（且今天没发过）。
                # DB 持久化防重：重启后内存标记归零，若 DB 记录今日已发则不重发
                # （2026-08-28 事故：同小时多次重启导致日报重复补发）
                if now.hour == target_hour and not self._digest_sent_today:
                    sent = await self.db.is_digest_sent_today(today_str)
                    if not sent:
                        # v2.0：日报前给"推送时没截到"的互动再补一次原帖截图（最后兜底）。
                        # 截图是内容兜底（B站纯文本提取常为空白），日报作为终版汇总
                        # 应尽力补全；失败/该条仍文本降级，不阻塞
                        if self.screenshotter:
                            digest_pending = await self.db.get_unnotified_digest()
                            await self._retry_screenshot_before_send(digest_pending)
                        for up in self.config.up_list:
                            await self.notifier.send_daily_digest(up.name, up.uid)
                        await self.db.mark_digest_sent(today_str)
                    self._digest_sent_today = True
            except Exception as e:
                logger.error(f"日报发送异常: {e}")
            await asyncio.sleep(60)  # 每分钟检查一次

    async def _immediate_notify_loop(self):
        """即时通知循环（仅场景一）：发现新互动逐条立即发送。
        priority 项的互动由 _poll_item 内联发送（更快），此处排除避免重复。
        非 priority 发送前兜底补截原帖截图（与场景二/三批量发送前兜底一致）。
        """
        interval = 30  # 每30秒扫一次
        logger.info(f"即时通知循环（场景一）: 每 {interval}s 检查")
        while self.running:
            try:
                # 获取 priority 项的 item_id 集合，用于排除（它们由 poll_priority_only 内联发送）
                priority_ids = await self.db.get_priority_item_ids()
                interactions = await self.db.get_unnotified_immediate(scene="scene1")
                # 发送前兜底：非 priority 互动的原帖若无截图文件则现场补截一次
                # （priority 属日常分享，通知不附原帖截图，跳过；文件已存在则零成本）
                non_priority = [
                    it for it in interactions
                    if it.get("item_id", "") not in priority_ids
                ]
                if self.screenshotter and non_priority:
                    await self._retry_screenshot_before_send(non_priority)
                for interaction in interactions:
                    # 跳过 priority 项的互动，避免与 _poll_item 内联发送竞争→重复邮件
                    if interaction.get("item_id", "") in priority_ids:
                        continue
                    up_name = self._get_up_name(interaction.get("up_uid", ""))
                    item_type = await self._get_item_type(interaction.get("item_id", ""))
                    await self.notifier.send_immediate(interaction, up_name, item_type)
                    await asyncio.sleep(random.uniform(1, 2))
            except Exception as e:
                logger.error(f"即时通知异常: {e}")
            await asyncio.sleep(interval)

    async def _priority_sub_batch_loop(self):
        """priority 子评论批量通知循环：合并为一封邮件发送（主评论仍走即时推送）"""
        interval = self.config.intervals.priority_sub_batch_seconds
        logger.info(f"priority子评论批量通知: 每 {interval}s 合并发送")
        while self.running:
            try:
                priority_ids = await self.db.get_priority_item_ids()
                if priority_ids:
                    for up in self.config.up_list:
                        await self.notifier.send_priority_sub_batch(up.name, up.uid)
            except Exception as e:
                logger.error(f"priority子评论批量通知异常: {e}")
            await asyncio.sleep(interval)

    async def _scene2_batch_notify_loop(self):
        """场景二批量通知循环：将队列中的互动合并为一封邮件发送"""
        interval = self.config.intervals.scene2_batch_seconds
        logger.info(f"场景二批量通知: 每 {interval}s 合并发送")
        while self.running:
            try:
                interactions = await self.db.get_unnotified_immediate(scene="scene2")
                if interactions:
                    # 发送前兜底：本次待发互动对应的原帖若无截图，现场补截一次
                    if self.screenshotter:
                        await self._retry_screenshot_before_send(interactions)
                    # 收集涉及的 UP主 名称
                    up_names = sorted({
                        self._get_up_name(it.get("up_uid", ""))
                        for it in interactions
                    })
                    up_name = "、".join(up_names)
                    await self.notifier.send_scene2_batch(up_name)
            except Exception as e:
                logger.error(f"场景二批量通知异常: {e}")
            await asyncio.sleep(interval)

    # ==========================================================
    # 场景三 调度循环
    # ==========================================================

    async def _scene3_discover_loop(self):
        """场景三发现循环：定时拉取切片员空间动态列表，发现新投稿"""
        interval = self.config.intervals.discover_interval
        logger.info(f"场景三发现循环: 每 {interval}s 执行")
        while self.running:
            try:
                for clip_up in self.config.scene3.clip_up_list:
                    await self.scene3.discover(clip_up)
            except Exception as e:
                logger.error(f"场景三发现异常: {e}")
            await asyncio.sleep(interval)

    async def _scene3_poll_loop(self):
        """场景三 L1 轮询循环：轮询普通切片视频（热点项由热点循环高频覆盖）"""
        interval = self.config.intervals.level1_poll_seconds
        logger.info(f"场景三 L1 轮询: 每 {interval}s 执行（固定节拍）")
        next_run = time.monotonic()
        while self.running:
            try:
                for clip_up in self.config.scene3.clip_up_list:
                    await self.scene3.poll_all(clip_up)
            except Exception as e:
                logger.error(f"场景三L1轮询异常: {e}")
            next_run += interval
            delay = next_run - time.monotonic()
            if delay < 0:
                next_run = time.monotonic()
                delay = 0
            await asyncio.sleep(delay)

    async def _scene3_hot_poll_loop(self):
        """场景三热点轮询：新切片/近期互动切片高频扫描"""
        interval = self.config.intervals.hot_poll_seconds
        logger.info(f"场景三热点轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for clip_up in self.config.scene3.clip_up_list:
                    await self.scene3.poll_hot(clip_up)
            except Exception as e:
                logger.error(f"场景三热点轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene3_level2_poll_loop(self):
        """场景三 L2 轮询循环：轮询 Level 2 切片视频（24~120h，低频）"""
        interval = self.config.intervals.level2_poll_seconds
        logger.info(f"场景三 L2 轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for clip_up in self.config.scene3.clip_up_list:
                    await self.scene3.poll_level2(clip_up)
            except Exception as e:
                logger.error(f"场景三L2轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene3_relevel_loop(self):
        """场景三重新分级循环：每5分钟检查活跃项年龄，触发 L1→L2→L0 流转"""
        interval = 300  # 5分钟
        logger.info(f"场景三重新分级: 每 {interval}s 执行")
        while self.running:
            try:
                for clip_up in self.config.scene3.clip_up_list:
                    await self.scene3.recheck_all_levels(clip_up)
            except Exception as e:
                logger.error(f"场景三重新分级异常: {e}")
            await asyncio.sleep(interval)

    async def _scene3_sweep_loop(self):
        """场景三子评论基线兜底扫查循环：防主评论列表间歇漏检导致的静默漏检"""
        interval = self.config.intervals.sub_sweep_interval
        logger.info(f"场景三子评论基线扫查: 每 {interval}s 执行")
        while self.running:
            try:
                await self.scene3.sweep_sub_comment_baselines()
            except Exception as e:
                logger.error(f"场景三子评论基线扫查异常: {e}")
            await asyncio.sleep(interval)

    async def _scene3_batch_notify_loop(self):
        """场景三批量通知循环：将队列中的互动合并为一封邮件发送（同场景二）"""
        interval = self.config.intervals.scene2_batch_seconds
        logger.info(f"场景三批量通知: 每 {interval}s 合并发送")
        while self.running:
            try:
                interactions = await self.db.get_unnotified_immediate(scene="scene3")
                if interactions:
                    # 发送前兜底：本次待发互动对应的原帖若无截图，现场补截一次
                    if self.screenshotter:
                        await self._retry_screenshot_before_send(interactions)
                    # 收集涉及的 UP主 名称（互动记录 up_uid=目标UP主，即目标UP主）
                    up_names = sorted({
                        self._get_up_name(it.get("up_uid", ""))
                        for it in interactions
                    })
                    up_name = "、".join(up_names)
                    await self.notifier.send_scene3_batch(up_name)
            except Exception as e:
                logger.error(f"场景三批量通知异常: {e}")
            await asyncio.sleep(interval)

    # ==========================================================
    # 场景四 调度循环
    # ==========================================================

    async def _scene4_discover_loop(self):
        """
        场景四发现循环（分级间隔，v2.1.1 流量优化）：逐 UP 判断拉取时机。

        背景：58 个其他UP的 space feed 全量拉取是流量主体。按 UP 活跃度分级——
        - 近期有动态（该UP存在 Level 1 帖，24h内发过）→ 30 分钟拉一次
        - 长期无动态（Level1=0）→ 18 小时拉一次
        新动态发现延迟：无动态 UP 最长 18h（入库时按 pub_ts 定级，不会当新互动误报）。

        每 60s 心跳检查一次到期情况；重启后 last_discover 为空 → 首轮全量拉一次
        （一次性 58 次请求，与旧实现单轮等价，随后按分级节奏执行）。
        """
        active_interval = self.config.intervals.scene4_discover_active_seconds
        idle_interval = self.config.intervals.scene4_discover_idle_seconds
        logger.info(
            f"场景四发现循环(分级): 有动态UP每{active_interval}s / 无动态UP每{idle_interval}s"
        )
        last_discover: dict = {}  # uid → 上次发现时间（内存态，重启后首轮全拉）
        while self.running:
            now = datetime.now()
            try:
                # 查一次 DB 拿全部 L1 帖，按 up_uid 分组判断各 UP 是否活跃（避免逐UP重复查询）
                l1_items = await self.db.get_items_by_level(1, source="scene4")
                l1_uids = {it.get("up_uid") for it in l1_items}
                for other_up in self.config.scene4.other_up_list:
                    interval = active_interval if other_up.uid in l1_uids else idle_interval
                    last = last_discover.get(other_up.uid)
                    if last is None or (now - last).total_seconds() >= interval:
                        await self.scene4.discover(other_up)
                        last_discover[other_up.uid] = now
            except Exception as e:
                logger.error(f"场景四发现异常: {e}")
            await asyncio.sleep(60)

    async def _scene4_poll_loop(self):
        """场景四 L1 轮询循环：轮询普通帖（热点项由热点循环高频覆盖）"""
        interval = self.config.intervals.scene4_poll_seconds
        logger.info(f"场景四 L1 轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for other_up in self.config.scene4.other_up_list:
                    await self.scene4.poll_all(other_up)
            except Exception as e:
                logger.error(f"场景四L1轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene4_hot_poll_loop(self):
        """场景四热点轮询：新帖/近期互动帖扫描（45 个其他 UP，单独用较长间隔控风控）"""
        interval = self.config.intervals.scene4_hot_poll_seconds
        logger.info(f"场景四热点轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for other_up in self.config.scene4.other_up_list:
                    await self.scene4.poll_hot(other_up)
            except Exception as e:
                logger.error(f"场景四热点轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene4_level2_poll_loop(self):
        """场景四 L2 轮询循环：轮询 Level 2 帖子（24~120h，低频）"""
        interval = self.config.intervals.level2_poll_seconds
        logger.info(f"场景四 L2 轮询: 每 {interval}s 执行")
        while self.running:
            try:
                for other_up in self.config.scene4.other_up_list:
                    await self.scene4.poll_level2(other_up)
            except Exception as e:
                logger.error(f"场景四L2轮询异常: {e}")
            await asyncio.sleep(interval)

    async def _scene4_relevel_loop(self):
        """场景四重新分级循环：每5分钟检查活跃项年龄，触发 L1→L2→L0 流转"""
        interval = 300  # 5分钟
        logger.info(f"场景四重新分级: 每 {interval}s 执行")
        while self.running:
            try:
                for other_up in self.config.scene4.other_up_list:
                    await self.scene4.recheck_all_levels(other_up)
            except Exception as e:
                logger.error(f"场景四重新分级异常: {e}")
            await asyncio.sleep(interval)

    async def _scene4_sweep_loop(self):
        """场景四子评论基线兜底扫查循环：防主评论列表间歇漏检导致的静默漏检"""
        interval = self.config.intervals.sub_sweep_interval
        logger.info(f"场景四子评论基线扫查: 每 {interval}s 执行")
        while self.running:
            try:
                await self.scene4.sweep_sub_comment_baselines()
            except Exception as e:
                logger.error(f"场景四子评论基线扫查异常: {e}")
            await asyncio.sleep(interval)

    async def _scene4_batch_notify_loop(self):
        """场景四批量通知循环：将队列中的互动合并为一封邮件发送（同场景二/三）"""
        interval = self.config.intervals.scene2_batch_seconds
        logger.info(f"场景四批量通知: 每 {interval}s 合并发送")
        while self.running:
            try:
                interactions = await self.db.get_unnotified_immediate(scene="scene4")
                if interactions:
                    # 发送前兜底：本次待发互动对应的原帖若无截图，现场补截一次
                    if self.screenshotter:
                        await self._retry_screenshot_before_send(interactions)
                    # 收集涉及的 UP主 名称（互动记录 up_uid=目标UP主，即目标UP主）
                    up_names = sorted({
                        self._get_up_name(it.get("up_uid", ""))
                        for it in interactions
                    })
                    up_name = "、".join(up_names)
                    await self.notifier.send_scene4_batch(up_name)
            except Exception as e:
                logger.error(f"场景四批量通知异常: {e}")
            await asyncio.sleep(interval)

    async def _archive_flush_loop(self):
        """GitHub 互动归档循环：每 flush_seconds 把队列写进归档仓"""
        interval = max(30, int(self.arch.cfg.flush_seconds))
        logger.info(f"互动归档 flush 循环: 每 {interval}s 执行")
        while self.running:
            try:
                await self.arch.flush("timer")
            except Exception as e:
                logger.error(f"互动归档 flush 异常: {e}")
            await asyncio.sleep(interval)

    async def _sub_cache_cleanup_loop(self):
        """
        子评论快照清理循环：每日删除已归档/已移除作品的快照。

        快照只服务于「未来互动」的父评论解析；作品归档即停止轮询，缓存随即可回收。
        只按作品生命周期清理，不按时间删——置顶楼里几天前的父评论仍可能被回复，
        按时间删会重新出现「邮件缺原评论」的问题。
        """
        interval = 24 * 3600
        logger.info("子评论快照清理循环: 每日执行（仅清理已归档/已移除作品）")
        while self.running:
            try:
                removed = await self.db.cleanup_sub_comment_cache()
                if removed:
                    logger.info(f"子评论快照清理: 删除 {removed} 条已归档作品的缓存")
            except Exception as e:
                logger.error(f"子评论快照清理异常: {e}")
            await asyncio.sleep(interval)

    async def _archive_cleanup_loop(self):
        """
        留档清理循环：每日清理超过 archive_keep_days 天的留档截图 PNG。

        邮件HTML发送时已内嵌 base64 图片，PNG 仅发送前读取用，
        过期删除不影响已留档邮件，磁盘占用进入稳态封顶。
        """
        keep_days = self.config.screenshot.archive_keep_days
        interval = 24 * 3600  # 每日执行一次
        logger.info(f"留档清理循环: 每日执行, 保留 {keep_days} 天")
        while self.running:
            try:
                save_dir = Path(self.config.screenshot.save_dir)
                if not save_dir.exists():
                    await asyncio.sleep(interval)
                    continue
                cutoff = datetime.now().timestamp() - keep_days * 86400
                removed = 0
                for f in save_dir.glob("*.png"):
                    try:
                        if f.stat().st_mtime < cutoff:
                            f.unlink()
                            removed += 1
                    except OSError as e:
                        logger.warning(f"留档清理失败 {f.name}: {e}")
                if removed:
                    logger.info(f"留档清理: 删除 {removed} 个过期截图")
            except Exception as e:
                logger.error(f"留档清理异常: {e}")
            await asyncio.sleep(interval)

    async def _retry_screenshot_before_send(self, interactions: list):
        """
        发送前按需补截：待发互动的原帖若无截图文件则现场补截。

        v2.0 起为唯一截图时机（入库不再截图）——只有真产生目标互动的帖子才会被截，
        且截图是最终内容兜底（B站纯文本提取常为空白，见 CHANGELOG 已知限制），
        所以不设张数上限：本批有多少互动就截多少（互动数本身有界，每张约2~5s，
        多等几秒无妨），单张失败/超时则该条空着（邮件自动降级文本渲染），
        不阻塞发送不形成积压。
        """
        save_dir = Path(self.config.screenshot.save_dir)
        for it in interactions:
            item_id = it.get("item_id", "")
            if not item_id:
                continue
            if (save_dir / f"dynamic_{item_id}.jpeg").exists():
                continue
            # av 降级项先试富化：内存动态列表缓存已含该视频真实动态ID时直接升级
            # （feed 刚恢复、发现轮次还没跑到该 UP 的窗口；零 API 成本）
            # 仅限 scene1：scene3 切片视频的 av 前缀是常态（视频本身无动态页），不得富化
            if item_id.startswith("av") and it.get("scene") == "scene1" and self.client:
                real_id = self.client.match_dynamic_id_from_cache(
                    it.get("up_uid", ""), item_id
                )
                if real_id and await self.db.promote_item_id(item_id, real_id):
                    logger.info(f"发送前 av 富化: {item_id} -> {real_id}")
                    item_id = real_id
                    it["item_id"] = real_id
            try:
                await self.screenshotter.take_dynamic_screenshot(item_id)
                logger.info(f"发送前补截成功: {item_id}")
            except Exception as e:
                logger.warning(f"发送前补截失败 ({item_id}): {e}")

    # ==========================================================
    # 辅助方法
    # ==========================================================

    def _get_up_name(self, up_uid: str) -> str:
        """根据 UID 查找 UP主 名称"""
        for up in self.config.up_list:
            if up.uid == up_uid:
                return up.name
        return f"UID:{up_uid}"

    async def _get_item_type(self, item_id: str) -> str:
        """根据 item_id 查找 item_type（用于邮件链接生成）"""
        return await self.db.get_item_type(item_id)
