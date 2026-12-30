# 修改模板快速开始

原始截图、标注和运行时模板在同一个 PR 中提交。

| 目录或文件 | 用途 |
| --- | --- |
| `ok_templates/` | 原始截图及 `coco_annotations.json`，仅供开发和验证 |
| `assets/templates/` | Split 导出的独立 PNG，随程序发布 |
| `src/data/FeatureList.py` | 代码使用的标签枚举 |

已有工作树若仍将 `ok_templates` 作为子模块，请先检查 `git -C ok_templates status --short`。保留本地修改和未跟踪截图后再切换。也可用全新工作树进行迁移，避免覆盖原子模块。

## 打开模板编辑器

在仓库根目录运行 `uv sync --locked` 和 `uv run --locked python main_debug.py`，打开模板页。

### Step 1 — 截图

**① 点击 Screenshot**

<img src="templates/0.png" alt="Screenshot button" width="700">

截图自动保存到 `ok_templates/`，推荐 3840×2160 全屏截图。

**② 截图完成后出现在列表中**

<img src="templates/1.png" alt="Screenshot listed" width="700">

---

### Step 2 — 标注

选中图片 → 点击 Markup

**③ Markup 界面**

<img src="templates/2.png" alt="Markup button" width="700">

**④ 点击绘制 → 框选目标元素（左上→右下）**

<img src="templates/3.png" alt="Draw bounding box" width="700">

**⑤ 输入模板名 → 确认**

<img src="templates/4.png" alt="Enter label name" width="700">

> 标签名必须与 `src/data/FeatureList.py` 中的值及代码调用一致。当前约定是小写英文 `snake_case`，按语义使用前缀/后缀，例如角色联络头像用 `contact_<name>`，战斗头像用 `battle_icon_<name>`，图标用 `<name>_icon`，同类变体用 `_2`、`_3`。分辨率专用模板只追加 `_2k` 或 `_4k`；代码通常传不带分辨率后缀的基础名，例如 `self.find_feature(feature=fL.esc)`，由 `get_feature_by_resolution()` 按窗口宽度选择 `esc`、`esc_2k` 或 `esc_4k`。不要沿用仓库中不存在的 `char_`、`box_` 等旧前缀约定。

**⑥ 标注完成**

<img src="templates/5.png" alt="Annotation done" width="700">

---

### Step 3 — 分割导出

点击 Save → 选择 "Split (Recommend)" → "assets (standalone app)" → OK

**⑦ 选择导出目标**

<img src="templates/6.png" alt="Save dialog" width="500">

**⑧ 导出完成**

<img src="templates/7.png" alt="Export done" width="400">

---

每个标签生成一张 `名称_宽x高_x_y.png`，宽高为原图分辨率。不要把原图放到 `assets/`。安装包从更新仓库获取文件，`deploy.txt` 只收录运行时切图。

### Step 4 — 验证并提交

```bash
uv run --locked python -m unittest tests.TestEssenceImageFeatures
git add ok_templates assets/templates src/data/FeatureList.py
git diff --cached --stat
git diff --cached --check
```

核对改动只包含本次标注涉及的文件。按实际分辨率验证标签与搜索区域后，向主仓库提交一个 PR。
