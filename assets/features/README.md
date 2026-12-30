# 独立图片特征

每组图片放在一个子目录中，使用同目录的 `manifest.json` 注册。调用时使用
`self.find_feature("wiki_back_button")` 或 `self.wait_click_feature("wiki_exit_button")`。
名称全局唯一，不要与 COCO 特征重名。修改清单或图片后重启应用。

- `size` 是基准宽高。每个特征的 `file` 指向组内 PNG，可在多处复用同一张图。
- `roi` 是基准画面中的搜索框，格式为左、上、宽、高。负坐标从右侧或底部起算，省略时搜索全图。
- `threshold` 优先采用调用参数，其次为特征、组、框架的默认值。显式传入的搜索框优先于 `roi`。
- `mask_color` 按 BGR 精确排除背景色，先生成遮罩再缩放。

`wiki/` 的六张原图和搜索区域来自 [MaaEnd 贡献者](https://github.com/MaaEnd/MaaEnd/tree/f69b7b270e06c49305d8a4ec3634b343c7d527ef/assets/resource)，按 [AGPL-3.0](../../LICENSE) 授权。清单由 ok-ef 整理。
