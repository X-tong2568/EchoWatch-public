# -*- coding: utf-8 -*-
"""动态正文/富内容解析测试：覆盖旧 desc 结构与 opus 新结构"""

import json
import unittest

from bili_client import (
    _extract_dynamic_content,
    _extract_post_rich_content,
    _parse_space_feed,
)


def make_item(dyn_id="D1", dyn_type="DYNAMIC_TYPE_DRAW", mod_dyn=None,
              comment_oid="C1", pub_ts=1700000000):
    """构造一条最小空间动态条目"""
    return {
        "id_str": dyn_id,
        "type": dyn_type,
        "basic": {"comment_id_str": comment_oid},
        "modules": {
            "module_dynamic": mod_dyn or {},
            "module_author": {"pub_ts": pub_ts},
        },
    }


class DynamicContentTest(unittest.TestCase):
    def test_legacy_desc_text(self):
        """旧结构：优先取 desc.text"""
        mod_dyn = {"desc": {"text": "  正文  ", "rich_text_nodes": []}}
        self.assertEqual(_extract_dynamic_content(mod_dyn), "正文")

    def test_legacy_desc_text_empty_falls_back_to_nodes(self):
        """旧结构：desc.text 为空时从 rich_text_nodes 拼接"""
        mod_dyn = {"desc": {"text": "", "rich_text_nodes": [
            {"type": "RICH_TEXT_NODE_TYPE_TEXT", "text": "你好"},
            {"type": "RICH_TEXT_NODE_TYPE_EMOJI", "emoji": {"text": "[笑]"}},
        ]}}
        self.assertEqual(_extract_dynamic_content(mod_dyn), "你好[笑]")

    def test_opus_summary_text(self):
        """opus 新结构：desc 为 None，正文在 major.opus.summary.text"""
        mod_dyn = {
            "desc": None,
            "major": {"type": "MAJOR_TYPE_OPUS",
                      "opus": {"summary": {"text": "opus 正文"}}},
        }
        self.assertEqual(_extract_dynamic_content(mod_dyn), "opus 正文")

    def test_opus_summary_nodes(self):
        """opus 新结构：summary.text 为空时从 rich_text_nodes 拼接"""
        mod_dyn = {
            "desc": None,
            "major": {"opus": {"summary": {
                "text": "",
                "rich_text_nodes": [
                    {"type": "RICH_TEXT_NODE_TYPE_TEXT", "text": "节点正文"},
                ],
            }}},
        }
        self.assertEqual(_extract_dynamic_content(mod_dyn), "节点正文")

    def test_archive_title_fallback(self):
        """视频帖 desc 为空时用 major.archive.title 兜底"""
        mod_dyn = {
            "desc": None,
            "major": {"archive": {"title": "视频标题"}},
        }
        self.assertEqual(_extract_dynamic_content(mod_dyn), "视频标题")

    def test_parse_space_feed_opus(self):
        """空间动态条目走 opus 结构时正文不再丢失"""
        data = {"items": [make_item(mod_dyn={
            "desc": None,
            "major": {"type": "MAJOR_TYPE_OPUS",
                      "opus": {"summary": {"text": "新动态"}}},
        })]}
        result = _parse_space_feed(data)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["content"], "新动态")
        self.assertEqual(result[0]["dynamic_id"], "D1")

    def test_parse_space_feed_av_uses_aid(self):
        """视频动态评论区 oid 仍取 archive.aid"""
        data = {"items": [make_item(
            dyn_type="DYNAMIC_TYPE_AV",
            comment_oid="DYN_OID",
            mod_dyn={
                "desc": {"text": "视频文案"},
                "major": {"archive": {"aid": 12345, "title": "视频标题"}},
            },
        )]}
        result = _parse_space_feed(data)
        self.assertEqual(result[0]["comment_oid"], "12345")
        self.assertEqual(result[0]["content"], "视频文案")


class RichContentTest(unittest.TestCase):
    def test_opus_emotes_and_pics(self):
        """opus 结构：表情和图片都要提取"""
        dci = {"modules": {"module_dynamic": {
            "desc": None,
            "major": {"opus": {
                "summary": {"rich_text_nodes": [
                    {"type": "RICH_TEXT_NODE_TYPE_EMOJI",
                     "emoji": {"text": "[笑]", "icon_url": "https://e/1.png"}},
                ]},
                "pics": [
                    {"url": "https://i/1.jpg"},
                    {"url": "https://i/2.jpg"},
                ],
            }},
        }}}
        rich = json.loads(_extract_post_rich_content(dci))
        self.assertEqual(rich["emote"]["[笑]"]["url"], "https://e/1.png")
        self.assertEqual([p["img_src"] for p in rich["pictures"]],
                         ["https://i/1.jpg", "https://i/2.jpg"])

    def test_legacy_draw_unchanged(self):
        """旧 draw 结构提取逻辑保持兼容"""
        dci = {"modules": {"module_dynamic": {
            "desc": {"rich_text_nodes": []},
            "major": {"draw": {"items": [{"src": "https://i/a.jpg"}]}},
        }}}
        rich = json.loads(_extract_post_rich_content(dci))
        self.assertEqual([p["img_src"] for p in rich["pictures"]],
                         ["https://i/a.jpg"])

    def test_dedupe_pictures(self):
        """draw 与 opus.pics 同图时只保留一份"""
        dci = {"modules": {"module_dynamic": {
            "desc": None,
            "major": {
                "draw": {"items": [{"src": "https://i/a.jpg"}]},
                "opus": {"pics": [{"url": "https://i/a.jpg"}]},
            },
        }}}
        rich = json.loads(_extract_post_rich_content(dci))
        self.assertEqual(rich["pictures"], [{"img_src": "https://i/a.jpg"}])


if __name__ == "__main__":
    unittest.main()
