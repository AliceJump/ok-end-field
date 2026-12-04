import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QGraphicsDropShadowEffect, QWidget

from src.gui.ConditionalRotationPanel import (
    _SKILL_KEY,
    _ULT_KEY,
    _ConditionDisplayCard,
    _ConditionEditDialog,
    _ConditionListEditDialog,
)


class TestConditionEditDialog(unittest.TestCase):
    """编辑弹窗往返测试：node → 弹窗 → to_node 应保持语义。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.parent = QWidget()
        cls.parent.resize(800, 600)
        cls.parent.show()

    @classmethod
    def tearDownClass(cls):
        cls.parent.close()

    def wait_for(self, condition, timeout=2):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition())

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_dialog_roundtrip_simple(self, _):
        node = {"if": "link", "then": ["e"]}
        dlg = _ConditionEditDialog(node, self.parent)
        result = dlg.to_node()
        self.assertEqual(result["if"], "link")
        self.assertEqual(result["then"], ["e"])
        self.assertNotIn("else", result)

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_dialog_drops_else(self, _):
        # else 已从 GUI 移除，含 else 的 node 编辑后 else 被丢弃
        node = {"if": {"all": ["ult1", "link"]}, "then": ["1", "2"], "else": ["3"]}
        dlg = _ConditionEditDialog(node, self.parent)
        result = dlg.to_node()
        self.assertEqual(result["if"], {"all": ["ult1", "link"]})
        self.assertEqual(result["then"], ["1", "2"])
        self.assertNotIn("else", result)

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_both_dialogs_restore_shadow_and_finish_close_animation(self, _):
        for dialog_type, value in ((_ConditionEditDialog, {}), (_ConditionListEditDialog, [])):
            for result in (QDialog.Accepted, QDialog.Rejected):
                with self.subTest(dialog=dialog_type.__name__, result=result):
                    dlg = dialog_type(value, self.parent)
                    dlg.show()
                    self.wait_for(lambda dlg=dlg: isinstance(dlg.widget.graphicsEffect(), QGraphicsDropShadowEffect))
                    self.assertTrue(dlg.isVisible())
                    self.assertIsInstance(dlg.widget.graphicsEffect(), QGraphicsDropShadowEffect)
                    dlg.done(result)
                    self.wait_for(lambda dlg=dlg: not dlg.isVisible())
                    self.assertFalse(dlg.isVisible())
                    self.assertEqual(dlg.result(), result)
                    self.assertIsNone(dlg.widget.graphicsEffect())
                    dlg.deleteLater()


class TestConditionBlockToggle(unittest.TestCase):
    """条件块启用/停用：数据标记、卡片显示、工具栏与右键入口。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.parent = QWidget()

    @classmethod
    def tearDownClass(cls):
        cls.parent.close()

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_card_state_follows_node(self, _):
        node = {"if": "link", "then": ["e"]}
        card = _ConditionDisplayCard(node)
        self.assertEqual(card.state_label.text(), "已启用")
        self.assertTrue(card.is_enabled())

        card.set_enabled(False)
        self.assertEqual(card.state_label.text(), "已停用")
        self.assertFalse(card.is_enabled())
        self.assertIs(node.get("enabled"), False)

        # 重新启用时移除字段，避免配置里留冗余 True
        card.set_enabled(True)
        self.assertEqual(card.state_label.text(), "已启用")
        self.assertNotIn("enabled", node)

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_click_state_label_emits_toggle(self, _):
        card = _ConditionDisplayCard({"if": "link", "then": ["e"]})
        card.show()
        received = []
        card.toggle_requested.connect(received.append)
        QTest.mouseClick(card.state_label, Qt.LeftButton)
        self.assertEqual(received, [card])
        card.deleteLater()

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_disable_repaints_card_immediately(self, _):
        """运行时切换必须立即重绘整卡灰化。

        回归点：QSS 后代选择器（`condCard[active=...] QLabel`）只在子控件被 polish
        时求值，改了卡片属性却不 polish 子控件的话，灰化要等卡片重建（重开弹窗）才
        出现——表现就是"切换后不更新"。这里把运行时切换后的渲染与一开始就停用的卡片
        做像素对比。
        """
        node = {"if": "skill>=2", "then": ["3", "sleep_1", "e"]}
        live = _ConditionDisplayCard(dict(node))
        live.resize(470, 80)
        live.show()
        QTest.qWait(50)
        live.set_enabled(False)
        QTest.qWait(50)

        rebuilt = _ConditionDisplayCard({**node, "enabled": False})
        rebuilt.resize(470, 80)
        rebuilt.show()
        QTest.qWait(50)

        a, b = live.grab().toImage(), rebuilt.grab().toImage()
        diff = sum(1 for y in range(a.height()) for x in range(a.width()) if a.pixel(x, y) != b.pixel(x, y))
        self.assertLess(diff / (a.width() * a.height()), 0.005)
        live.deleteLater()
        rebuilt.deleteLater()

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_edit_dialog_keeps_disabled_flag(self, _):
        dlg = _ConditionEditDialog({"if": "link", "then": ["e"], "enabled": False}, self.parent)
        result = dlg.to_node()
        self.assertEqual(result, {"if": "link", "then": ["e"], "enabled": False})

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_toggle_button_tracks_selection(self, _):
        dlg = _ConditionListEditDialog(
            [{"if": "link", "then": ["e"]}, {"if": "link", "then": ["1"], "enabled": False}],
            self.parent,
        )
        # 无选中时按钮不可用
        self.assertFalse(dlg.toggle_btn.isEnabled())

        # 选中启用块 → 按钮显示「禁用」，点一下变停用
        dlg._on_card_selected(dlg._cards[0], 0)
        self.assertTrue(dlg.toggle_btn.isEnabled())
        self.assertEqual(dlg.toggle_btn.text(), "禁用")
        dlg.toggle_btn.click()
        self.assertEqual(dlg.toggle_btn.text(), "启用")
        self.assertIs(dlg.to_ast()[0].get("enabled"), False)
        self.assertEqual(dlg._cards[0].state_label.text(), "已停用")

        # 选中停用块 → 按钮显示「启用」，点一下恢复
        dlg._on_card_selected(dlg._cards[1], 1)
        self.assertEqual(dlg.toggle_btn.text(), "启用")
        dlg.toggle_btn.click()
        self.assertEqual(dlg.toggle_btn.text(), "禁用")
        self.assertNotIn("enabled", dlg.to_ast()[1])
        self.assertEqual(dlg._cards[1].state_label.text(), "已启用")

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_toggle_state_survives_reorder(self, _):
        # 上移/下移会重建卡片，停用标记必须跟着节点走而不是卡片序号
        dlg = _ConditionListEditDialog([{"if": "link", "then": ["e"]}, {"if": "link", "then": ["1"]}], self.parent)
        dlg._on_card_selected(dlg._cards[0], 0)
        dlg.toggle_btn.click()
        dlg._move(1)
        self.assertEqual(dlg.to_ast()[1], {"if": "link", "then": ["e"], "enabled": False})
        self.assertEqual(dlg._cards[1].state_label.text(), "已停用")


class TestSkillDecimalSpin(unittest.TestCase):
    """技力条件的一位小数支持：数字框语义 + 写回格式。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.parent = QWidget()

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_skill_atom_loads_one_decimal(self, _):
        dlg = _ConditionEditDialog({"if": "skill>=1.5", "then": ["1"]}, self.parent)
        row = dlg.cond_editor._atom_rows[0]
        self.assertEqual(row["combo"].currentData(), _SKILL_KEY)
        self.assertEqual(row["spin"].decimals(), 1)
        self.assertAlmostEqual(row["spin"].value(), 1.5)
        # 往返不能把小数条件降级成 link（历史上 int() 解析会把 "1.5" 吞掉）
        self.assertEqual(dlg.to_node()["if"], "skill>=1.5")

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_skill_atom_writes_whole_number_without_suffix(self, _):
        dlg = _ConditionEditDialog({"if": "skill>=2", "then": ["1"]}, self.parent)
        self.assertEqual(dlg.to_node()["if"], "skill>=2")

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_ult_atom_keeps_integer(self, _):
        dlg = _ConditionEditDialog({"if": "ult2", "then": ["1"]}, self.parent)
        row = dlg.cond_editor._atom_rows[0]
        self.assertEqual(row["spin"].decimals(), 0)
        self.assertEqual(dlg.to_node()["if"], "ult2")

    @patch("src.gui.ConditionalRotationPanel._tr", side_effect=lambda x: x)
    def test_switching_atom_type_reconfigures_spin(self, _):
        dlg = _ConditionEditDialog({"if": "ult3", "then": ["1"]}, self.parent)
        row = dlg.cond_editor._atom_rows[0]
        row["combo"].setCurrentIndex(row["combo"].findData(_SKILL_KEY))
        self.assertEqual(row["spin"].decimals(), 1)
        self.assertAlmostEqual(row["spin"].minimum(), 0.1)
        self.assertAlmostEqual(row["spin"].maximum(), 3.0)
        row["combo"].setCurrentIndex(row["combo"].findData(_ULT_KEY))
        self.assertEqual(row["spin"].decimals(), 0)
        self.assertAlmostEqual(row["spin"].minimum(), 1.0)
        self.assertAlmostEqual(row["spin"].maximum(), 4.0)


if __name__ == "__main__":
    unittest.main()
