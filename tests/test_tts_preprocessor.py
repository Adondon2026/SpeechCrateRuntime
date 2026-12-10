import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engines import normalize_maritime
from tts_preprocessor import preprocess_for_tts


class TestTTSPreprocessor(unittest.TestCase):
    def test_emoji_and_repeated_punctuation(self):
        r = preprocess_for_tts("你好😂！今天怎么样？？？")
        self.assertEqual(r.text, "你好！今天怎么样？")
        self.assertIn("移除 Emoji/装饰图标", r.changes)
        self.assertIn("规范标点与合并重复", r.changes)

    def test_repeated_exclamation(self):
        r = preprocess_for_tts("你好！！！")
        self.assertEqual(r.text, "你好！")

    def test_soft_newline_short_phrase(self):
        r = preprocess_for_tts("好的\n我们明天出发")
        self.assertEqual(r.text, "好的，我们明天出发")
        self.assertEqual(len(r.segments), 1)

    def test_list_item_boundaries(self):
        r = preprocess_for_tts("第一点\n第二点\n第三点")
        self.assertEqual(r.text, "第一点。第二点。第三点")

    def test_numbered_and_bullet_lists(self):
        r = preprocess_for_tts("- 检查主机状态\n- 检查雷达回波\n- 确认VHF 16频道")
        self.assertEqual(r.text, "检查主机状态。检查雷达回波。确认VHF 16频道")

    def test_hard_paragraph_boundary(self):
        r = preprocess_for_tts("第一段通知完成\n\n第二段准备靠泊")
        self.assertEqual(r.segments, ["第一段通知完成", "第二段准备靠泊"])
        self.assertGreater(r.paragraph_pause_ms, 0)

    def test_protect_decimal(self):
        r = preprocess_for_tts("今天是3.14，水深12.5米。")
        self.assertIn("3.14", r.text)
        self.assertIn("12.5", r.text)

    def test_protect_time_colon(self):
        r = preprocess_for_tts("10:30开始，预计14:45:00到达。")
        self.assertIn("10:30", r.text)
        self.assertIn("14:45:00", r.text)

    def test_protect_semantic_programming_symbols(self):
        r = preprocess_for_tts("我们用 C++ 和 Python，还有 C# 与 Node.js。")
        self.assertIn("C++", r.text)
        self.assertIn("C#", r.text)
        self.assertIn("Node.js", r.text)

    def test_markdown_link_extracts_label_and_skips_bare_url(self):
        r = preprocess_for_tts("请查看[海事局通告](https://msa.example.com/123)，备用地址 https://backup.example.com 。")
        self.assertIn("海事局通告", r.text)
        self.assertNotIn("https://", r.text)
        self.assertNotIn("backup.example.com", r.text)

    def test_markdown_code_block_and_inline_code(self):
        raw = "请运行 `server.py` 启动服务。\n```python\nprint('ignore me')\n```\n完成后汇报。"
        r = preprocess_for_tts(raw)
        self.assertIn("server.py", r.text)
        self.assertNotIn("ignore me", r.text)
        self.assertEqual(len(r.segments), 2)

    def test_markdown_headings_and_bold(self):
        r = preprocess_for_tts("### 航行简报\n当前 **航速正常**，请保持警惕。")
        self.assertEqual(r.text, "航行简报。当前 航速正常，请保持警惕。")

    def test_mixed_zh_en_and_date_number_for_fst(self):
        r = preprocess_for_tts("2026年11月23日，AIS system ready，航速3.5节。")
        self.assertIn("2026年11月23日", r.text)
        self.assertIn("AIS system ready", r.text)
        self.assertIn("3.5", r.text)

    def test_maritime_normalizer_hook(self):
        r = preprocess_for_tts("航向083°，航速3.5 kn，VHF守听正常🚢！", normalizer=normalize_maritime)
        self.assertEqual(r.text, "航向零八三度，航速3.5节，V H F守听正常！")

    def test_empty_and_emoji_only_and_punctuation_only(self):
        for raw in ("", "   \n\n  ", "😂😂🚢✅", "！！！？？？。。。", "https://example.com"):
            r = preprocess_for_tts(raw)
            self.assertTrue(r.skipped, f"Expected skipped=True for {raw!r}, got {r.text!r}")
            self.assertEqual(r.segments, [])

    def test_empty_brackets_cleaned(self):
        r = preprocess_for_tts("你好（😂）！测试[https://example.com]完成。")
        self.assertEqual(r.text, "你好！测试完成。")

    def test_quotes_and_wrappers_stripped_without_breaking_english_contractions(self):
        r = preprocess_for_tts("收到，“你好”！请查阅《航行通告》和「重庆港」信息（一号泊位），don't stop，'test'。")
        self.assertNotIn("“", r.text)
        self.assertNotIn("”", r.text)
        self.assertNotIn("《", r.text)
        self.assertNotIn("「", r.text)
        self.assertNotIn("（", r.text)
        self.assertIn("don't", r.text)
        self.assertIn("收到，你好！请查阅航行通告和重庆港信息一号泊位，don't stop，test。", r.text)

    def test_bracket_tag_and_em_dash(self):
        r = preprocess_for_tts("【告警】航向偏移——请立即核查。")
        self.assertEqual(r.text, "告警，航向偏移，请立即核查。")

    def test_three_modes_comparison(self):
        raw = "好的😂\n我们出发！！！"
        r_off = preprocess_for_tts(raw, mode="off")
        r_clean = preprocess_for_tts(raw, mode="clean_only")
        r_full = preprocess_for_tts(raw, mode="full")
        self.assertIn("😂", r_off.text)
        self.assertNotIn("😂", r_clean.text)
        self.assertIn("！！！", r_clean.text)
        self.assertEqual(r_full.text, "好的，我们出发！")

    def test_invisible_chars_and_fullwidth_spaces(self):
        r = preprocess_for_tts("\ufeff你好\u200b\u3000世界")
        self.assertEqual(r.text, "你好 世界")

    def test_ellipsis_and_mixed_punctuation(self):
        r = preprocess_for_tts("嗯……我想想。。。好吧，。！？")
        self.assertEqual(r.text, "嗯，我想想。好吧？")

    def test_keycap_emoji_and_arrows(self):
        r = preprocess_for_tts("1️⃣ 准备离泊 → 2️⃣ 驶入航道 ✅")
        self.assertNotIn("1️⃣", r.text)
        self.assertNotIn("→", r.text)
        self.assertNotIn("✅", r.text)

    def test_invalid_mode_raises(self):
        with self.assertRaises(ValueError):
            preprocess_for_tts("你好", mode="unknown")


if __name__ == "__main__":
    unittest.main(verbosity=2)
