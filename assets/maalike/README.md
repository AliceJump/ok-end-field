# MaaLike 流程资源

## 终末地百科

资源来自 [MaaEnd/MaaEnd](https://github.com/MaaEnd/MaaEnd/tree/f69b7b270e06c49305d8a4ec3634b343c7d527ef/assets/resource)，由 MaaEnd 贡献者按 [AGPL-3.0](../../LICENSE) 授权。

**已有模板不要重复放进 `assets/patterns/`。** 接入或更新流程时，先检查 `assets/templates/` 和 `assets/patterns/`。框架模板直接在 Pipeline 的 `template` 字段填写特征名，已有独立模板填写相对路径。只有现有模板无法复用时，才按任务目录添加缺少的图片，并注明来源。

- `pipeline/ReadWiki.json` 使用百科首页标注的 `wiki_exit`，菜单入口复用 `terminal_enter`。列表底部提示和翻页共用 `WikiNextPage.png`。保留 JSONC 注释和 720p 坐标。
- `default_pipeline.json` 和 [三张百科模板](../patterns/ReadWiki) 来自上述版本的同名文件，图片原目录为 `image/ReadWiki/`。
- `pipeline/SceneMenu.json` 由 ok-ef 改编自上游 `pipeline/SceneManager/SceneMenu.json` 中的 `__ScenePrivateWorldEnterMenuList` 和 `__ScenePrivateMenuListEnterMenuWiki`。任务先调用 `ensure_main()` 回到大世界，再打开百科。清理结束后由 Pipeline 的 `WikiExitButton` 点击关闭按钮。

执行入口为 `ReadWikiTask`。

## 武器升级

「日常一条龙」的「其他」分组中可勾选武器升级。任务默认关闭，执行时会消耗游戏内材料。

流程和模板来自 [MaaEnd/MaaEnd 的 031e1211](https://github.com/MaaEnd/MaaEnd/tree/031e121128b7c86fe51cebd21a38c08d5f3d57dc/assets/resource)，由 MaaEnd 贡献者按 [AGPL-3.0](../../LICENSE) 授权。

- `WeaponUpgradeTask` 运行 `WeaponUpgradeStart`。沿用上游 `pipeline/Weapon.json`，结束时用已有的 `terminal_enter` 判断是否回到大世界。
- 公共节点取自上游 `pipeline/Common/Button/LevelUpButton.json` 和 `pipeline/Interface/MouseMoveReset.json`。对应的独立模板在 `assets/patterns/` 下保留上游 `image/` 中的相对路径。
- `SceneMenu.json` 用 OK-EF 的按键映射进入贵重品库，用 `reward_ok` 关闭材料返还弹窗，最后用 `ensure_main()` 回到大世界。

## 验证

截图、OCR、模板匹配和输入使用 OK-EF 的任务环境，无需安装 MaaFramework 或单独下载 MaaEnd。`MaaLikeMixin` 仅支持已接入流程需要的节点。

更新后运行 `uv run --locked python -m unittest tests.TestReadWikiTask tests.TestWeaponUpgradeTask`。
