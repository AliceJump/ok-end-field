import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok.feature.Box import Box
from ok.util.config import Config

from src.tasks.onetime.DailyTask import DailyTask
from src.tasks.onetime.WeaponUpgradeTask import WeaponUpgradeTask
from tests.TestReadWikiTask import ReplayTask, screen, stamp


class TestWeaponUpgradeTask(unittest.TestCase):
    def setUp(self):
        self.host = ReplayTask(width=1280, height=720)
        self.host.wait_until.side_effect = lambda condition, **_: condition()
        self.host._wait_freezes = Mock()
        self.host.ocr.return_value = []

    def replay(self, entry, *frames):
        remaining = iter(frames)

        def advance(*args, **kwargs):
            self.host.frame = next(remaining, None)

        advance()
        self.host.click.side_effect = advance
        self.host.press_key.side_effect = advance
        self.host.ensure_main.side_effect = advance
        return [node.name for node in self.host.run_task(entry).nodes]

    def test_daily_weapon_upgrade_is_opt_in(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(Config, "config_folder", directory):
            daily = DailyTask(SimpleNamespace(scene=None, pause_start=None, debug=False), SimpleNamespace())
        group = daily.CFG_OTHER_TASKS
        options = daily.config_type[group]["options"]
        plan = {item[0]: item for item in daily.build_task_plan()}
        migrated = daily.config_value_migrations[group]({"⭐造装备": True}, group)
        daily._account_override_for = Mock(return_value={})
        self.assertIn("武器升级", options)
        self.assertNotIn("武器升级", daily.default_config[group])
        self.assertNotIn("武器升级", migrated)
        _, run, selected = plan["⭐武器升级"]
        self.assertIs(run.__self__.task_class, WeaponUpgradeTask)
        for choices in ([], ["造装备"], ["武器升级"]):
            daily.config = {group: choices}
            self.assertEqual(selected(), "武器升级" in choices)

    def test_weapon_sort_add_confirm_and_return(self):
        # 模拟品质降序 → 武器等级降序 → 武器等级升序，排序文字决定下拉菜单的相对识别区域。
        def ocr(*, frame, box, match):
            texts = [("武器", 29, 51), ("升序" if frame[0, 0, 0] == 3 else "降序", 191, 652)]
            if frame[0, 0, 0] in (0, 1):
                texts.append(("品质", 46, 652))
            if frame[0, 0, 0] == 1:
                texts.append(("武器等级", 46, 603))
            return (
                [
                    Box(x, y, 30, 18, name=text)
                    for text, x, y in texts
                    if box.x <= x < box.x + box.width
                    and box.y <= y < box.y + box.height
                    and any(pattern.search(text) for pattern in match)
                ]
                if frame[0, 0, 0] < 4
                else []
            )

        self.host.ocr.side_effect = ocr
        pages = [screen("Weapon/WeaponDetails", 1208, 647) for _ in range(4)]
        for i, page in enumerate(pages):
            page[0, 0] = i
        details = screen("Common/Button/LevelUpButtonHover", 1212, 650)
        upgrade = screen("Weapon/AddUpgradeMaterialButton", 1206, 67)
        selected = screen("Common/Button/LevelUpButton", 1212, 649)
        stamp(selected, "Weapon/UpgradeMaterialsDelete", 99, 517)
        world = screen()
        menu = self.host._maa_features.get_feature_by_name(world, "terminal_enter").mat
        world[19 : 19 + menu.shape[0], 1215 : 1215 + menu.shape[1]] = menu
        trace = self.replay("WeaponUpgradeStart", screen(), *pages, details, upgrade, selected, screen(), world)
        self.host.press_key.assert_called_once_with("n")
        self.assertEqual(trace.count("MouseMoveReset"), 2)
        self.assertEqual(trace.count("WeaponUpgradeConfirmUpgradeLevel"), 1)
        self.assertEqual(trace[-1], "WeaponUpgradeWeaponFinished")
        self.assertEqual(self.host.click.call_count, 7)
        self.host.ensure_main.assert_called_once()

    def test_weapon_does_not_confirm_without_material(self):
        self.host.frame = screen("Common/Button/LevelUpButton", 1212, 649)
        with self.assertRaisesRegex(TimeoutError, "WeaponUpgradeConfirmUpgradeLevel"):
            self.host.run_task("WeaponUpgradeConfirmUpgradeLevel")
        self.host.click.assert_not_called()
