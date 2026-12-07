# -*- coding: utf-8 -*-
"""兜底登录 Cookie 读取与启用逻辑测试（不发真实网络请求）"""

import asyncio
import json
import os
import tempfile
import unittest

from bili_client import BiliClient


class FallbackCookieTest(unittest.TestCase):
    def test_disabled_without_config(self):
        """未配置 Cookie 文件：读取为空串，兜底直接返回 None"""
        client = BiliClient()
        self.assertEqual(client._load_fallback_cookie(), "")
        self.assertIsNone(
            asyncio.run(client._get_dynamics_with_login_cookie("401315430"))
        )

    def test_load_valid_file(self):
        """有效 JSON 数组：拼成 Cookie 请求头，跳过缺字段项"""
        path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False, encoding="utf-8"
            ) as f:
                json.dump([
                    {"name": "SESSDATA", "value": "abc"},
                    {"name": "bili_jct", "value": "def"},
                    {"name": "broken"},
                ], f)
                path = f.name
            client = BiliClient(fallback_cookie_file=path)
            self.assertEqual(
                client._load_fallback_cookie(), "SESSDATA=abc; bili_jct=def"
            )
        finally:
            if path:
                os.unlink(path)

    def test_invalid_json_returns_empty(self):
        """损坏的 JSON：返回空串，不抛异常"""
        path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False, encoding="utf-8"
            ) as f:
                f.write("{not-json")
                path = f.name
            client = BiliClient(fallback_cookie_file=path)
            self.assertEqual(client._load_fallback_cookie(), "")
        finally:
            if path:
                os.unlink(path)

    def test_missing_file_returns_empty(self):
        """文件不存在：返回空串，不抛异常"""
        client = BiliClient(fallback_cookie_file="Z:/no/such/cookie.json")
        self.assertEqual(client._load_fallback_cookie(), "")


if __name__ == "__main__":
    unittest.main()
