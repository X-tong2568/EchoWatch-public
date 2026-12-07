# -*- coding: utf-8 -*-
"""归档时间字段测试：优先评论 ctime，回退发现时间"""

import unittest

from echowatch_archive import _entry_time, _entry_day


class ArchiveTimeTest(unittest.TestCase):
    def test_ctime_priority(self):
        """有 ctime 时用评论发布时间（2026-12-06 20:28:20）"""
        item = {"ctime": 1796560100,
                "discovered_at": "2026-12-07 14:02:17"}
        self.assertEqual(_entry_time(item), "2026-12-06 20:28:20")
        self.assertEqual(_entry_day(item), "2026-12-06")

    def test_fallback_discovered(self):
        """无 ctime（老数据）时回退 discovered_at"""
        item = {"ctime": 0,
                "discovered_at": "2026-12-07 14:02:17"}
        self.assertEqual(_entry_time(item), "2026-12-07 14:02:17")

    def test_missing_time_returns_now(self):
        """两者都缺失时返回当前时间（格式正确）"""
        self.assertRegex(
            _entry_time({}),
            r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$",
        )


if __name__ == "__main__":
    unittest.main()
