# -*- coding: utf-8 -*-
"""热点判定与调度逻辑测试：发布时间窗口 + 近期互动窗口 + 翻页上限 + 并发"""

import asyncio
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bili_client import BiliClient
from monitor_scene1 import Scene1Monitor
from monitor_scene2 import Scene2Monitor


class FakeDB:
    """只实现热点判定所需的互动查询"""

    def __init__(self, recent_ids):
        self.recent_ids = set(recent_ids)
        self.last_since = None

    async def get_recent_interaction_item_ids(self, item_ids, since):
        self.last_since = since
        return self.recent_ids & set(item_ids)


def make_monitor(recent_ids):
    mon = Scene1Monitor.__new__(Scene1Monitor)
    mon.config = SimpleNamespace(
        intervals=SimpleNamespace(hot_window_hours=2.0))
    mon.db = FakeDB(recent_ids)
    return mon


def ts(hours_ago):
    return (datetime.now() - timedelta(hours=hours_ago)).strftime(
        "%Y-%m-%d %H:%M:%S")


class HotIdsTest(unittest.TestCase):
    def test_publish_within_window_is_hot(self):
        """发布时间在 2 小时内 → 热点"""
        items = [
            {"item_id": "new", "first_seen_at": ts(1)},
            {"item_id": "old", "first_seen_at": ts(10)},
        ]
        hot = asyncio.run(make_monitor([])._hot_ids(items))
        self.assertEqual(hot, {"new"})

    def test_recent_interaction_is_hot(self):
        """旧帖最近有互动 → 热点"""
        items = [
            {"item_id": "old-hit", "first_seen_at": ts(10)},
            {"item_id": "old-miss", "first_seen_at": ts(10)},
        ]
        hot = asyncio.run(make_monitor(["old-hit"])._hot_ids(items))
        self.assertEqual(hot, {"old-hit"})

    def test_empty_items(self):
        hot = asyncio.run(make_monitor(["x"])._hot_ids([]))
        self.assertEqual(hot, set())


class FakeClient:
    """按页数模拟主评论接口；每页都返回粉丝评论（mid != UP）"""

    get_comment_type = staticmethod(BiliClient.get_comment_type)

    def __init__(self, pages=5):
        self.pages = pages
        self.calls = 0

    async def get_comments(self, oid, comment_type, pagination_str="", mode=2):
        self.calls += 1
        reply = {
            "rpid": self.calls,
            "member": {"mid": 99, "uname": "fan"},
            "content": {"message": "hi"},
            "ctime": 0,
            "rcount": 0,
            "up_action": {"like": False},
        }
        return {
            "replies": [reply],
            "top_replies": [],
            "cursor": {
                "is_end": self.calls >= self.pages,
                "pagination_reply": {"next_offset": "cursor-%d" % self.calls},
            },
        }

    async def get_sub_comments(self, **kwargs):
        return {"replies": [], "page": {"count": 0, "size": 10}}


def make_scene2():
    mon = Scene2Monitor.__new__(Scene2Monitor)
    mon.client = FakeClient(pages=5)
    mon.config = SimpleNamespace(
        intervals=SimpleNamespace(
            hot_window_hours=24.0, poll_concurrency=2, l1_max_pages=1,
            hot_max_pages=3, topic_follow_window=10),
        thresholds=SimpleNamespace(
            level1_hours=24, level2_hours=120, archive_hours=168),
    )
    db = AsyncMock()
    db.get_sub_baseline = AsyncMock(return_value={"last_rcount": 999})
    db.insert_interaction = AsyncMock(return_value=1)
    db.set_up_interacted = AsyncMock()
    db.upsert_sub_baseline = AsyncMock()
    db.get_recent_interaction_item_ids = AsyncMock(return_value=set())
    mon.db = db
    mon._disabled_until = {}
    mon._polling_l1 = False
    mon._polling_hot = False
    mon._polling_l2 = False
    return mon


def make_item(item_id="i1"):
    return {
        "item_id": item_id,
        "comment_oid": "123",
        "item_type": "DYNAMIC_TYPE_DRAW",
        "monitor_level": 1,
        "is_priority": 0,
        "first_seen_at": ts(1),
    }


class PollItemPagesTest(unittest.IsolatedAsyncioTestCase):
    async def test_max_pages_one(self):
        """普通 L1 帖只请求 1 页"""
        mon = make_scene2()
        await mon._poll_item(make_item(), SimpleNamespace(uid="401315430",
                                                         name="x", topics=[]),
                             max_pages=1)
        self.assertEqual(mon.client.calls, 1)

    async def test_max_pages_three(self):
        """热点帖请求 3 页"""
        mon = make_scene2()
        await mon._poll_item(make_item(), SimpleNamespace(uid="401315430",
                                                         name="x", topics=[]),
                             max_pages=3)
        self.assertEqual(mon.client.calls, 3)


class PollItemsConcurrencyTest(unittest.IsolatedAsyncioTestCase):
    async def test_concurrency_capped(self):
        """并发扫描不超过 poll_concurrency"""
        mon = make_scene2()
        active = {"now": 0, "peak": 0}

        async def fake_poll(item, up, max_pages=None):
            active["now"] += 1
            active["peak"] = max(active["peak"], active["now"])
            await asyncio.sleep(0.02)
            active["now"] -= 1

        mon._poll_item = fake_poll
        items = [make_item("i%d" % i) for i in range(6)]
        await mon._poll_items(items, None, 1)
        self.assertLessEqual(active["peak"], 2)
        self.assertEqual(active["peak"], 2)


class PollHotSelectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_hot_items(self):
        """poll_hot 只把热点项交给扫描"""
        mon = make_scene2()
        mon._collect_items = AsyncMock(
            return_value=([make_item("normal")], [make_item("hot")]))
        mon._poll_items = AsyncMock()
        await mon.poll_hot(SimpleNamespace(uid="401315430", name="x",
                                           topics=[12345]))
        mon._poll_items.assert_awaited_once()
        passed = mon._poll_items.await_args.args[0]
        self.assertEqual([it["item_id"] for it in passed], ["hot"])


class TopicFollowWindowTest(unittest.IsolatedAsyncioTestCase):
    async def test_latest_and_anchor_windows(self):
        """最新 N 条 + 锚点向更早 N 条进入热点"""
        mon = make_scene2()
        timeline = [make_item("i%d" % i) for i in range(30)]
        mon.db.get_items_by_level = AsyncMock(return_value=timeline)
        mon.db.get_hot_items = AsyncMock(return_value=timeline)
        # 锚点 = 第 15 条（i15），窗口 10 → i15~i24
        mon.db.get_last_interacted = AsyncMock(return_value="i15")
        normal, hot = await mon._collect_items(
            SimpleNamespace(uid="401315430", name="x", topics=[12345]))
        hot_ids = {it["item_id"] for it in hot}
        expected = {"i0", "i1", "i2", "i3", "i4", "i5", "i6", "i7", "i8", "i9",
                    "i15", "i16", "i17", "i18", "i19", "i20", "i21", "i22",
                    "i23", "i24"}
        self.assertEqual(hot_ids, expected)
        self.assertEqual({it["item_id"] for it in normal},
                         {it["item_id"] for it in timeline} - expected)


if __name__ == "__main__":
    unittest.main()
