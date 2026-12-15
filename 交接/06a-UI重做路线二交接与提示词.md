# 06a　UI 重做（路线二：Web 前端 + Python 单入口后端）交接文档与开发提示词

> **日期**：2026-12-13  
> **基准提交**：`comic-workbench` `0a9c367`（全量离屏回归 **386 / 386** 通过，未改动任何业务代码）  
> **定位**：供下一会话无缝接手，直接从 Phase 0 开工；保留旧版 PySide6 入口作对照与安全网，直至新 UI 全量验收完成。

---

## 一、已拍板的关键决策（下一轮无需再反复确认）

1. **技术路线**：**路线二（Web 前端 + Python 单入口本地后端）**
   - **前端**：`React 18/19 + TypeScript + Vite + Tailwind CSS`（置于 `comic-workbench/web/`）。
   - **桌面外壳**：优先 **`pywebview`（Windows 原生 Edge WebView2）**，由 Python 单入口启动（双击 `启动工作台.bat` 直接拉起，关窗整个进程同步退出，零僵尸守护进程、零 Electron 180MB 膨胀、无需安装 Rust）。
   - **本地通信**：Python 内置本地服务（FastAPI + uvicorn，绑定 `127.0.0.1:0` 随机空闲端口 + 每次启动生成随机 Bearer/Query Token 防本机跨站访问），静态产物由 Vite 构建后直接托管，开发态支持 Vite HMR 热重载。
   - **字层渲染铁律（单源真相，防后期维护双套排版）**：**前端绝不自行模拟 29 套本地漫画字体的不规则气泡换行**。后端继续用 PySide6 离屏渲染（复用 `canvas.py` 的 `render_page_layers` / `shape_layout.py`）实时输出单气泡或整页透明字层 PNG（带版本号缓存 + 防抖），前端画布只负责「底图 + 后端透明字层 + 矢量交互层（多边形框选/顶点拖拽/切割补块/擦除与排版蒙版/状态着色/裁切标/扫描线）」，确保**预览与 9 种导出成图 100% 像素一致**。
2. **默认启动主题**：**日间原稿风（Manuscript Light）**，支持右上角一键及 `Ctrl+Shift+T` 无闪烁切换 **夜间爱藏风（Collector's Dark）**。
3. **窗口标题栏**：**优先追求极致美观——自定义 36px 极简无边框出版风标题栏**（几何印章 Logo + 软件名 + 精简流程/操作 + 昼夜切换 + 极细线条 `— / □ / ×`，关闭键悬停仅显朱砂红；`pywebview` `frameless=True` 配合拖拽区、本地文件路径拖放桥接与 Win32 原生缩放贴靠）。
4. **本地动效与图标素材**：直接复用 `e:\manga\ui-moments\`（MIT 开源）中的原生 HTML/CSS/JS 微交互与 `1.5px` 线性 SVG 图标语言。
5. **向后安全网**：开发期间**不要删除或破坏**现有 `app.py` 及 386 项测试；新 UI 通过新入口（如 `web_app.py` / 启动参数切换）并行演进，后端 API 层新增对应测试，前端核心流补 Playwright E2E 测试。

---

## 二、当前环境与项目资产盘点（省去重新摸底）

### 2.1 本机已验证环境
- **工作区根**：`e:\manga`
- **核心项目**：`e:\manga\comic-workbench`
- **历史 UI 备份**：`e:\manga\comic-workbench_ui_backup_20261211`（只读参考）
- **Python 虚拟环境**：`e:\manga\comic-workbench\.venv\Scripts\python.exe`（Python 3.12，`PySide6 6.12.0`、`QtSvg: True`、`OpenCV`、`ONNXRuntime`、`FontTools`、`WinRT OCR`）
- **Node 工具链**：全局已安装 `node` / `npm`；**未安装 Rust/Cargo**（因此不选 Tauri）
- **旧版全量回归命令**：`.venv\Scripts\python.exe -X utf8 tests/run_isolated.py`（59 个测试文件、386 项用例；其中 37 个文件纯测底层业务/存储/OCR/翻译/导出，22 个文件测旧 PySide6 `Workbench`）

### 2.2 可直接复用的 Python 业务后端模块（严禁重写核心算法）
| 分层 | 核心模块 | 职责说明 |
| :--- | :--- | :--- |
| 会话与流程门面 | `workbench_service.py`（`ChapterSession`）、`workflow_service.py`、`practice.py` | 章节会话控制、撤销管理、5 步流程计算、自动接续状态机、新手示例工程生成 |
| 数据与撤销 | `storage.py`（Schema v14）、`undo_store.py`、`secret_store.py` | SQLite 工程库、自动备份升级、人工保护判定 `is_bubble_replaceable`、磁盘溢写批量撤销 |
| 导入与预处理 | `page_import.py`、`import_service.py`、`preprocessing.py` | 单页/文件夹/整部多章自动发现原稿目录、截图裁边建议、本地 2× 超分与版本切换 |
| 识别与气泡几何 | `auto_dialogue.py`、`ocr_engine.py`、`dialogue_service.py`、`region_groups.py` | CTD + PP-OCRv6 + manga-ocr 离线检测识别、两阶段安全重识、拆并气泡、WinOCR 回退 |
| 翻译与角色 | `translation_context.py`、`translation_provider.py`、`translation_jobs.py`、`role_vision.py`、`role_changes.py` | 三档上下文（快翻/标准/精翻）、WorkBuddy 交换与兼容 API、看图校对说话人/听话人、定向重译 |
| 排版与生成字层 | `shape_layout.py`、`emphasis.py`、`lettering_fonts.py`、`font_catalog.py`、`variant_model.py`、`variant_fit.py`、`generated_pixels.py`、`gen_provider.py`、`generative_jobs.py` | 29 套内置字体（`fonts/`）、不规则气泡逐行换行、句内局部加粗、长短译试排、第四档生成式嵌字 |
| 校对、书架与导出 | `review_data.py`、`library_store.py`、`manga_reader.py`、`exports.py`、`export_formats.py`、`canvas.py`（`render_page_layers`） | 整章风险扫描、跨页伏笔双句联改、跨章称呼记忆、作品书架与续读进度、9 种导出格式（PNG/JPEG/WebP/分层 PSD/CBZ/PDF/EPUB/JSON/TXT）+ 拟声词透明层 |

### 2.3 `ui-moments` 本地精选组件映射（位于 `e:\manga\ui-moments\`）
| 组件 ID | 本地源码位置 | 漫译工作台落点 | 动效约束 |
| :--- | :--- | :--- | :--- |
| `paper-fold` | `gallery/loaders/originals.mjs` (L5-50) | OCR 识别、整章翻译、超分处理异步加载态 | 默认折纸感，适配朱砂红 / 香槟金 |
| `ink-switch` | `gallery/originals/index.html` (L386-396) | 着色、整句粗体、自动选字、拟声词总显隐开关 | `160ms cubic-bezier(0.23,1,0.32,1)` |
| `leaf-tabs` | `gallery/originals/index.html` (L445-458) | 悬浮胶囊 `[原图 \| 译文]`、顶栏 `[原稿 \| 墨韻]` 主题切 | 键盘触发时 `0ms` 瞬切 |
| `step-track` | `gallery/originals/gestures.html` (L324-329) | 顶栏 5 步流程条（导入→找对白→翻译→校对→导出） | 状态推进 `180ms ease-out` |
| `odometer-stepper` | `gallery/originals/index.html` (L429-442) | 页码步进 `04 / 21`、字号步进 `28 px` | 点击微滚 `120ms`，手输 `0ms` |
| `plan-picker` | `gallery/originals/inputs.html` (L316-325) | 4 档翻译卡片、3×3 导出格式卡片 | `0–4px` 锐利边框切换 |
| `copy-morph` | `gallery/originals/actions.html` (L230-238) | WorkBuddy 提示词复制、导出目录复制 | 点击变对勾，1.4s 复原 |
| `download-ring` | `gallery/originals/actions.html` (L264-273) | 整章导出按钮进度环与完成对勾 | 圆弧平滑推进 |
| `stroke-checklist` | `gallery/originals/inputs.html` (L255-263) | 整章校对清单定稿划线勾选 | 仅低频定稿态触发 |

> **克制原则（emil-design-eng）**：所有高频键盘导航（`Ctrl+K` 命令面板、`←/→` 翻页、`[`/`]` 切气泡、`Ctrl+Enter` 定稿下一句、`Esc` 回画布、按住空格看原图）**严格 0ms 零动画**，并全局尊重 `prefers-reduced-motion`。

---

## 三、视觉规范速查（双主题 Token + 四大漫画工艺）

### 3.1 避坑红线
- 严禁赛博紫/电光青霓虹渐变、发光外影、大面积重模糊毛玻璃、厚重彩色阴影、二次元贴纸。
- 所有面板/按钮/输入框/卡片圆角严格限定 **`0px–4px`**，仅底部悬浮胶囊与拨动开关允许全胶囊圆角（`999px`）。
- 全部图标采用统一 **`1.5px` 等线宽线性 SVG**。

### 3.2 CSS 变量双主题 Token（根节点 `data-theme="light" | "dark"`，默认 `"light"`）

```css
/* 日间原稿风（Manuscript Light · 默认） */
:root, [data-theme="light"] {
  --bg-app: #F5F2EB;
  --bg-panel: #FAF8F4;
  --bg-surface: #FFFFFF;
  --bg-surface-hover: #EFECE4;
  --bg-canvas: #F2EFE7;
  --bg-capsule: #1C1C1E;
  --fg-capsule: #F5F2EB;
  --border-subtle: #D8D3C8;
  --border-strong: #1C1C1E;
  --border-active: #1C1C1E;       /* 选中态 1.5px 墨黑 */
  --text-primary: #18181A;
  --text-secondary: #666560;
  --text-muted: #8E8B83;
  --accent-primary: #C93B2B;      /* 唯一视觉锚点：朱砂印泥红 */
  --accent-primary-hover: #B53122;
  --accent-gold: #8C7355;
  --guide-line: rgba(107, 158, 190, 0.48);  /* 非感光青蓝原稿参考线 */
  --screentone-dot: rgba(24, 24, 26, 0.07);
  /* 业务 6 态语义色（解决旧版青绿/绿撞色） */
  --status-doubt: #C93B2B;        /* 原文疑点 */
  --status-overflow: #9B3B78;     /* 排不下/字过小 */
  --status-check: #B86D14;        /* 自动识别待核对 */
  --status-todo: #3A769B;         /* 待翻译 */
  --status-machine: #8C7355;      /* 机器草稿（古铜金，与绿色拉开） */
  --status-done: #2D6E4E;         /* 已定稿（松烟墨绿） */
}

/* 夜间爱藏风（Collector's Dark） */
[data-theme="dark"] {
  --bg-app: #111113;
  --bg-panel: #18181B;
  --bg-surface: #202024;
  --bg-surface-hover: #27272C;
  --bg-canvas: #0D0D0F;
  --bg-capsule: rgba(20, 20, 23, 0.92);
  --fg-capsule: #EAE8E3;
  --border-subtle: #2A2A2E;
  --border-strong: #3F3F46;
  --border-active: #C5B08B;       /* 选中态 1px 哑光暖香槟金 */
  --text-primary: #EAE8E3;
  --text-secondary: #9A9AA0;
  --text-muted: #686870;
  --accent-primary: #D93829;
  --accent-primary-hover: #E54536;
  --accent-gold: #C5B08B;
  --guide-line: rgba(197, 176, 139, 0.25);  /* 夜间裁切标与毫米标尺 */
  --screentone-dot: rgba(255, 255, 255, 0.055);
  --status-doubt: #E55346;
  --status-overflow: #D67CB6;
  --status-check: #E0A348;
  --status-todo: #68A8CE;
  --status-machine: #C5B08B;
  --status-done: #5BB082;
}
```

### 3.3 字体与四大漫画工艺
- **衬线双语编号眉标**：`Source Han Serif SC / Noto Serif SC / Georgia`（如 `01 目録 // COLLECTION`、`02 盤面 // CANVAS`、`03 対白 // DIALOGUE`、`04 角色 // ROLES`、`05 嵌字 // TYPOGRAPHY`）。
- **正文**：`Inter / Segoe UI / Microsoft YaHei UI`，`12px–13px`；大字可读模式 `Ctrl+Shift+L` 放大正文编辑与提示至 `18–21px`。
- **数字**：`JetBrains Mono / Consolas` + `font-variant-numeric: tabular-nums`。
- **工艺 1 — 原稿裁切十字标（トンボ / Tonbo）**：画布漫画页外缘 `1px` SVG 四角双线直角 + 四边中点十字；日间叠绘淡非感光青蓝双层参考内框，夜间在画布顶部与左侧叠绘毫米级细刻度标尺。
- **工艺 2 — 极细网点（Screentone）**：`radial-gradient(var(--screentone-dot) 1px, transparent 1px)` + `background-size: 6px 6px`，仅用于画布底纹、模块标题栏底纹、进度条填充内部。
- **工艺 3 — 28px 竖排出版索引条与朱砂小方章**：左侧最外缘 `28px` 竖排 `writing-mode: vertical-rl` 切换「頁次 / 書架 / 檢査」；顶栏右侧 `1px solid var(--accent-primary)` 朱砂红小方章「自動」切换自动接续。
- **工艺 4 — 极简扫描动效**：自动找对白/翻译运行时，对应页卡片轻亮细边 + 网点进度，画布页内滑过 `1px` 细扫描线（无炫光），气泡线框轻柔浮现，状态栏配迷你 `paper-fold` 加载动效。

### 3.4 必须完整承接的核心界面与功能（禁止退化为简化 Demo）
1. **36px 定制无边框出版风标题栏 + 极细 28px 盘面眉标**：彻底干掉旧版三层 ~150px 顶部堆叠与割裂的深色整行 `Guide` 横幅；顶栏集成 5 步单行 `FlowBar`、全局搜索 `Ctrl+K`、内联下一步主操作（保留 `F6` 聚焦回车执行）、朱砂方章「自動」、昼夜切换与极细 `— / □ / ×`。
2. **首页（HomeView）**：原稿纸扉页、双页漫画对比样张（`<1080px` 自动隐藏让位，绝不截断「最近打开」）、可滚动最近工程列表、升格「作品书架」、保留「导入图片 / 导入文件夹 / 打开工程 / 粘贴截图 Ctrl+V / 新建空工程 / 试用示例 / 自动接续」。
3. **主编辑器四区**：
   - 左栏（可折叠）：`28px` 竖排索引（頁次/書架/檢査）+ 缩略图页栏（支持拖拽改序、右键改名/删除/插页、网点进度条）+ 底部 `+ 导入漫画`。
   - 中央画布：Tonbo 裁切标装裱 + 底图 + **后端 Qt 离屏渲染透明字层** + 矢量气泡多边形交互层（圈选 `N`、顶点拖动、切割 `C`、补块、删除 `D`、擦除区/排版区分画、拟声词图层、双击编译文、按住空格看原图、滚轮翻页）+ **底部居中悬浮胶囊**（`[原图|译文]` + `< 页码 >` + 缩放 + 工具组[空选禁用切/删] + 撤销/重做 + 着色 + 朱砂主操作按钮）。
   - 右栏（可折叠，320–350px）：未选中气泡时「本页对白」占满 100% 高度（底部仅留 32px 轻提示，杜绝末条裁切）；选中后 1px 分格为 `03 対白`（原文 + 疑点采纳/忽略 + 译文 + 句内强调 + 重译 + `定稿·下一句 Ctrl+Enter`）、`04 角色`（可折叠：说话人/听话人/看图校对/角色建议）、`05 嵌字`（可折叠双行呼吸布局：29 族字体 + 字号步进 + 整句粗体 + 自动选字 + 贴合状态 + 长短译试排 + 编辑区域菜单）。
   - 底栏（26px）：引擎/模型状态、`paper-fold` 异步进度与停止、快捷键提示、大字可读开关 `Ctrl+Shift+L`、指南 `F1`。
4. **核心业务模态/抽屉全覆盖**：整章校对（原图/译图双窗对比 + 折叠的跨页伏笔与跨章记忆规则）、翻译设置（4 档 `plan-picker` + WorkBuddy `copy-morph` / 兼容 API）、9 格式导出（3×3 锐利卡片 + `download-ring`）、双语阅读器（复用装裱画布与悬浮胶囊 + 翻页/连滚 + 原位校改 + 书签）、作品书架、看图校对角色、长短译试排、字太小检查、裁边与超分、拟声词编辑、章节资料与人物关系、命令面板 `Ctrl+K`、操作指南 `F1`。

---

## 四、建议分阶段推进顺序（每阶段独立可运行验收）

- **Phase 0（骨架与双主题地基）**：建 `comic-workbench/server/`（FastAPI + `ChapterSession` 路由 + 离屏 Qt 字层渲染池 + 随机端口/Token）与 `comic-workbench/web/`（Vite + React + TS + Tailwind + 双主题 CSS 变量 + `ui-moments` 精选组件 + 36px 无边框 `pywebview` 壳），先跑通空壳启动、无边框拖拽/缩放、昼夜切换与本地文件拖放路径验证。
- **Phase 1（首页 + 书架 + 导入闭环）**：对接最近工程、示例工程 `practice.py`、单图/多章目录导入 `import_service`、作品书架 `library_store`，打通真实 `.comicproj` 打开。
- **Phase 2（核心画布 + 主编辑器四区）**：跑通底图加载、后端透明字层实时渲染、SVG/Canvas 多边形圈选/顶点拖修/切割删除/擦除排版蒙版、底部悬浮胶囊、左右可折叠分格面板、全部核心快捷键（`Ctrl+K`/`Ctrl+Z`/`Ctrl+Enter`/`F6`/`Space`/`N`/`C`/`D`）与异步 OCR 进度推送（SSE/WebSocket）。
- **Phase 3（翻译 + 整章校对 + 9 格式导出）**：接通 3 档/4 档翻译与 WorkBuddy 交换、整章双图校对/伏笔/跨章记忆、9 格式导出与进度反馈。
- **Phase 4（双语阅读器 + 其余专业弹窗 + 全量收口）**：接通双语阅读器、角色看图校对、长短译试排、裁边超分、拟声词编辑、章节资料、Playwright E2E 回归测试与双主题实机视觉终验；确认全部稳妥后再切换默认启动入口。

---

## 五、可直接复制给下一轮 AI 的开局提示词

将下面代码块整体复制到新会话即可无缝开工：

```markdown
请先用 `read_file` 完整阅读交接文档 `e:\manga\comic-workbench\交接\06a-UI重做路线二交接与提示词.md`，里面已锁定全部架构决策、双主题 Design Token、漫画出版工艺细节、后端模块清单与 `e:\manga\ui-moments\` 组件映射。

请严格遵守以下执行要求：
1. **技术架构**：在 `e:\manga\comic-workbench\` 内并行搭建新 UI，**不要删除或破坏现有 `app.py` 与 386 项旧测试**。采用：
   - 前端：`comic-workbench/web/`（React + TypeScript + Vite + Tailwind CSS）
   - 桌面壳：`pywebview`（Windows 原生 Edge WebView2，`frameless=True` 自定义 36px 出版风无边框标题栏，单入口 Python 启动）
   - 后端：`comic-workbench/server/`（FastAPI 本地服务，绑定 `127.0.0.1:0` + 每次启动随机 Token，复用 `ChapterSession`、`storage.py` 等全部现有业务模块，并用 PySide6 离屏 `render_page_layers` 作为**唯一字层出图引擎**以保证所见即所得）
2. **默认主题与视觉红线**：
   - 默认启动为**日间原稿风（Manuscript Light）**，支持一键和 `Ctrl+Shift+T` 无闪烁切换**夜间爱藏风（Collector's Dark）**。
   - 严格使用交接文档中的 CSS 变量 Token、0–4px 容器圆角（仅底部悬浮胶囊与开关用胶囊圆角）、1px 漫画分格线、Tonbo 裁切标、6px 极细网点、28px 竖排索引条、朱砂方章「自動」，以及从 `e:\manga\ui-moments\` 精选移植的微交互和 `1.5px` 线性 SVG 图标。
   - 严禁赛博霓虹紫/电光青配色、重毛玻璃、彩色阴影与廉价炫光；高频键盘操作严格 0ms 零动画。
3. **本轮任务范围 — 先做 Phase 0 + Phase 1**：
   - 先核查本机 `.venv` 是否需要安装 `fastapi`、`uvicorn`、`pywebview`（用 `uv` 规范管理依赖或先告知确认），搭好 `server/` + `web/` + `web_app.py` 单入口骨架；
   - 实现完整双主题变量体系、36px 自定义无边框出版风标题栏（含原生拖动、最大化/还原、关闭键悬停朱砂红、昼夜无闪烁切换）、`ui-moments` 核心基础控件（`ink-switch`、`leaf-tabs`、`paper-fold`、`step-track`）与首页（HomeView）+ 真实工程打开/试用示例/导入对接；
   - 每完成一个子里程碑，先自测后端单测与前端构建，并确认旧测试 `.venv\Scripts\python.exe -X utf8 tests/run_isolated.py` 零退化，再截图给我验收，确认后推进 Phase 2（核心画布与编辑器四区）。
```

### 后续阶段续作短提示词（Phase 2 / 3 / 4 可直接复用）

```markdown
请先阅读 `e:\manga\comic-workbench\交接\06a-UI重做路线二交接与提示词.md` 并检查当前 `comic-workbench/server/` 与 `comic-workbench/web/` 的已完成进度。
现在继续推进 **Phase <2 / 3 / 4>**（严格遵循交接文档的双主题 Token、漫画出版工艺、0–4px 分格红线与「字层由 Python Qt 离屏单一出图」原则，不破坏旧测试）。完成后汇报变更文件、测试结果与截图自查情况。
```
