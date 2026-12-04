"""M1 桁架扣件术语规整单元测试（覆盖 TRAP-22 / TRAP-25 / TRAP-54）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scaffoldkit.db_store import StageRigLedger
from scaffoldkit.seed_loader import load_scf_baseline_seed
from scaffoldkit.rigging_parser.service import TrussKitLexiconService


class TestTrussKitLexicon(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = StageRigLedger(Path(self._tmp.name) / "scaffoldkit.sqlite3")
        load_scf_baseline_seed(self.store.connection)
        self.svc = TrussKitLexiconService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_unicode_nfkc_preserves_char_spans(self) -> None:
        """TRAP-25: 含全角与组合音标输入在规范化匹配后仍保留原文字符跨度。"""
        parsed = self.svc.parse_scf_request("重型快拆扣́ Ｔ４００", "2026-12-02T10:00:00Z")
        self.assertGreaterEqual(len(parsed.scf_spans), 1)
        for sp in parsed.scf_spans:
            self.assertGreaterEqual(sp.scf_orig_start, 0)
            self.assertLessEqual(sp.scf_orig_end, len(parsed.rigkit_query))
            self.assertGreater(sp.scf_orig_end, sp.scf_orig_start)
        self.assertEqual(parsed.scf_lex_gen, self.svc.current_scf_lex_gen())

    def test_equivalence_and_overlap_detection(self) -> None:
        """TRAP-22: 对称等价组归并并检出重叠窗口映射冲突。"""
        before = self.svc.current_scf_lex_gen()
        res = self.svc.upsert_scf_rule(
            {
                "rule_id": "L-CONFLICT-99",
                "source": "重型快拆扣",
                "canonical": "50mm铝桁架旋转双扣件修订版",
                "priority": 35,
                "equiv_group": "rig-swivel",
                "eff_start": "2026-06-01T00:00:00Z",
                "eff_end": "2026-12-31T00:00:00Z",
            },
            "2026-12-02T10:30:00Z",
        )
        self.assertEqual(res["lexicon_generation"], before + 1)
        self.assertGreaterEqual(res["overlap_count"], 1)
        parsed = self.svc.parse_scf_request("重型快拆扣 主架", "2026-12-02T10:35:00Z")
        self.assertTrue(len(parsed.scf_overlaps) >= 1)
        self.assertTrue(len(parsed.scf_equiv_map) >= 1)

    def test_dirty_query_graceful_degradation(self) -> None:
        """TRAP-54: 空白与符号噪音查询优雅退化而不抛未捕获异常。"""
        parsed = self.svc.parse_scf_request("   \t\n   ", "2026-12-02T10:00:00Z")
        data = parsed.serialize_scf_query()
        self.assertEqual(data["expanded_terms"], [])
        self.assertEqual(data["spans"], [])

    def test_upsert_rule_increments_lexicon_generation(self) -> None:
        g0 = self.svc.current_scf_lex_gen()
        out = self.svc.upsert_scf_rule(
            {
                "rule_id": "L-EXTRA-01",
                "source": "新增业务别名",
                "canonical": "标准替代词条",
                "priority": 18,
                "equiv_group": "grp-extra",
                "eff_start": "2026-01-01T00:00:00Z",
                "eff_end": "2027-01-01T00:00:00Z",
            },
            "2026-12-02T10:40:00Z",
        )
        self.assertEqual(out["lexicon_generation"], g0 + 1)
        self.assertEqual(self.svc.current_scf_lex_gen(), g0 + 1)

    def test_expired_rule_not_applied(self) -> None:
        self.svc.upsert_scf_rule(
            {
                "rule_id": "L-EXPIRED-01",
                "source": "旧季临时缩写",
                "canonical": "已作废标准名",
                "priority": 50,
                "equiv_group": "grp-old",
                "eff_start": "2025-01-01T00:00:00Z",
                "eff_end": "2025-12-31T00:00:00Z",
            },
            "2026-12-02T10:00:00Z",
        )
        parsed = self.svc.parse_scf_request("旧季临时缩写", "2026-12-02T10:00:00Z")
        self.assertNotIn("已作废标准名", parsed.scf_terms)

    def test_future_and_expired_rules_never_rewrite_or_expand(self) -> None:
        """晚于查询时刻生效或已经过期的规则不参与改写、等价展开或召回。"""
        self.svc.upsert_scf_rule(
            {
                "rule_id": "L-FUTURE-01",
                "source": "未来缩写",
                "canonical": "未来规范词",
                "priority": 99,
                "equiv_group": "grp-future",
                "eff_start": "2027-06-01T00:00:00Z",
                "eff_end": "2028-01-01T00:00:00Z",
            },
            "2026-12-02T10:00:00Z",
        )
        self.svc.upsert_scf_rule(
            {
                "rule_id": "L-PAST-01",
                "source": "过期缩写",
                "canonical": "过期规范词",
                "priority": 99,
                "equiv_group": "grp-past",
                "eff_start": "2025-01-01T00:00:00Z",
                "eff_end": "2025-12-31T00:00:00Z",
            },
            "2026-12-02T10:00:00Z",
        )
        parsed = self.svc.parse_scf_request("未来缩写 过期缩写", "2026-12-02T10:00:00Z")
        self.assertNotIn("未来规范词", parsed.scf_terms)
        self.assertNotIn("过期规范词", parsed.scf_terms)
        self.assertTrue(all(sp.scf_match_kind == "none" for sp in parsed.scf_spans))
        # 窗口边界左闭右开：起点时刻生效，终点时刻已失效
        self.svc.upsert_scf_rule(
            {
                "rule_id": "L-EDGE-01",
                "source": "边界缩写",
                "canonical": "边界规范词",
                "priority": 99,
                "equiv_group": "grp-edge",
                "eff_start": "2026-12-02T10:00:00Z",
                "eff_end": "2026-12-02T11:00:00Z",
            },
            "2026-12-02T09:00:00Z",
        )
        on_start = self.svc.parse_scf_request("边界缩写", "2026-12-02T10:00:00Z")
        self.assertIn("边界规范词", on_start.scf_terms)
        on_end = self.svc.parse_scf_request("边界缩写", "2026-12-02T11:00:00Z")
        self.assertNotIn("边界规范词", on_end.scf_terms)

    def test_equivalence_expansion_recovers_old_alias(self) -> None:
        """同一简称的等价组成员（含旧型号别名）展开为召回词以找回旧件。"""
        parsed = self.svc.parse_scf_request("重型快拆扣", "2026-12-02T10:00:00Z")
        terms = list(parsed.scf_terms)
        self.assertIn("50mm铝桁架旋转双扣件", terms)
        # S-01 与 S-02 经别名/规范词连通在同一等价类，低优先规范词也应可被找回
        self.assertIn("轻型展板塑料卡扣", terms)
        # 等价组标识符不是业务词条，不得污染召回词
        self.assertNotIn("rig-swivel", terms)

    def test_partial_substring_rule_keeps_original_token(self) -> None:
        """错规格防护：仅子串命中时保留原 token，规范词只作扩展，不整体挤掉原匹配。"""
        self.svc.upsert_scf_rule(
            {
                "rule_id": "L-SHORT-01",
                "source": "快拆",
                "canonical": "塑料展板卡扣",
                "priority": 10,
                "equiv_group": "grp-short",
                "eff_start": "2026-01-01T00:00:00Z",
                "eff_end": "2027-01-01T00:00:00Z",
            },
            "2026-12-02T10:00:00Z",
        )
        parsed = self.svc.parse_scf_request("快拆扣主架专用", "2026-12-02T10:00:00Z")
        span = parsed.scf_spans[0]
        self.assertEqual(span.scf_match_kind, "partial")
        self.assertEqual(span.scf_matched_key, "快拆")
        self.assertEqual(span.scf_rewritten, "快拆扣主架专用")
        self.assertIn("快拆扣主架专用", parsed.scf_terms)
        self.assertIn("塑料展板卡扣", parsed.scf_terms)
        # 字符区间仍指向原文且合法
        self.assertEqual(parsed.rigkit_query[span.scf_orig_start:span.scf_orig_end], "快拆扣主架专用")

    def test_exact_match_still_fully_rewritten(self) -> None:
        """精确命中规则仍整段改写，并标注 exact。"""
        parsed = self.svc.parse_scf_request("重型快拆扣", "2026-12-02T10:00:00Z")
        span = next(sp for sp in parsed.scf_spans if sp.scf_normalized == "重型快拆扣")
        self.assertEqual(span.scf_match_kind, "exact")
        self.assertEqual(span.scf_rule_id, "S-01")
        self.assertEqual(span.scf_rewritten, "50mm铝桁架旋转双扣件")

    def test_dialog_history_carryover(self) -> None:
        parsed = self.svc.parse_scf_request(
            "确认细则",
            "2026-12-02T10:00:00Z",
            ["重型快拆扣 主架"],
        )
        self.assertTrue(len(parsed.scf_terms) >= 1)
        with self.assertRaises(ValueError):
            self.svc.upsert_scf_rule(
                {"rule_id": "L-BAD", "source": "a", "canonical": "b", "eff_start": "2026-12-01T00:00:00Z", "eff_end": "2026-11-01T00:00:00Z"},
                "2026-12-02T10:00:00Z",
            )


if __name__ == "__main__":
    unittest.main()
