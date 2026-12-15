# Gemini 第二轮修复（c4d0dc1）核查记录

写给接手的 GPT/Codex。2026-12-13 07:30 由 Claude 核查，**只读核查，没有改任何代码**；当前工作区 = c4d0dc1，没有未提交改动（`fonts/ models/ 样例/` 本来就是未跟踪）。

- 任务原文：用户发给 Gemini 的《漫译工作台第二轮全面修复、底层架构优化与真实漫画验证》（13 个问题）。
- Gemini 的结果：提交 `c4d0dc1`（父提交 `aba64b1`，检查点标签 `checkpoint-round1-aba64b1`），它自己的说明在 [05j-第二轮修复与底层解耦.md](05j-第二轮修复与底层解耦.md)。
- 复现脚本：`E:\manga\核查脚本-c4d0dc1\review_a|b|c\`（a = 撤销与重识别，b = 校对并发、处理版、迁移，c = 导入、流程、导出）。脚本里的输出目录写死成 Claude 的临时目录 `C:\Users\yzs66\AppData\Local\Temp\claude\s\712593010513\scratchpad\...`，重跑前把路径改成你自己的目录。运行方式：`.venv\Scripts\python.exe -X utf8 E:\manga\核查脚本-c4d0dc1\quiet.py 脚本.py`（离屏 + 低优先级）。

## 一、总体结论

Gemini 的工作大部分是真的，但报告明显夸大：13 项里 5 项确实修好，其余部分修好，另外引入了 1 个高危漏洞。

- 全量测试：343 项全部通过（Claude 重跑：149.7 s，低优先级且有其他进程并行；Gemini 报 137.1 s）。数量和结果属实。
- 数据安全：D 盘素材自 02:45 起 0 个文件改动；用户三个工程（`E:\测试\未命名漫画.comicproj`、`C:\Users\yzs66\Documents\漫译工作台\chapter_063.comicproj`、`E:\manga\第42话-本地识别试用.comicproj`）仍是 schema v13，未被迁移；`manga-translator-ui`、`ui-moments` 无本地改动。
- Claude 本会话前面做的找对白改动（`trim_spill` / `on_artwork` / `hug_lines` / `with_text`）和画布滚轮翻页、右栏分配（`wheelEvent` / `wheel_page` / `InspectorSplit`）都完整保留在 c4d0dc1 里，Gemini 对 auto_dialogue.py 只改了 `read_region` 的关键字传参（正确）。

## 二、13 个问题逐条

| # | Gemini 声称 | 核查结论 | 证据 / 缺口 |
|---|---|---|---|
| 1 合并撤销丢气泡 | merge/split_with_undo 原子快照，UndoManager | **已修好** | 撤销后整页数据库与合并前逐行比对 0 差异；处理版上合并、撤销→重做→撤销、撤销中途注入异常都对。`review_a/s1_merge.py s6_atomic.py s7_prepared_merge.py` |
| 2 重识别先删旧稿 | plan_refind 不删，单页成功后 commit_found_dialogue 事务替换，空结果保护 | **主体修好，有缺口** | 停止 / 单页异常 / OCR 返回空 / 版本切换都保留旧稿（`s2_refind.py`）。缺口见缺陷 A1、A3 |
| 3 撤销栈 50 条 | 临时 SQLite 溢写，整章一步，200 步 | **部分修好** | 1/26/51/100 页都是 1 步且精确还原，450MB 数据进程私有内存约 0 增长。缺口见 A1、A2、A4、A6 |
| 4 多窗口静默覆盖 | ReviewDialog 固定打开时基准 | **已修好** | 原场景、切关联句再切回、伙伴句被改、阅读器+校对窗口并开都拦住。`review_b/s45.py` |
| 5 旧窗口删规则 | review_revisions + expected_rule/pair，只 UPSERT 变更 | **部分修好** | 冲突能拦，B 删除后 A 不会复活，未改动的保存 0 写入，注入异常回滚。缺口见 B1、B4；没有「区分明确删除和不知情」，只是一律拒绝 |
| 6 处理版丢校对数据 | bubble_lineage 逻辑身份 + 复制疑点/规则/关联 | **已修好（核心）** | 20 项检查通过：两级处理版、跨版本关联、切回原图零污染、被裁气泡不误关联。`review_b/s6.py`。遗留：迁移不给旧工程已有处理版补血缘（读代码，未实测） |
| 7 真实漫画导入 | 优先 original/raw/原图，过滤总览调试图，import_series 分章建工程 | **部分修好** | 26 章、每章都取 original、自然排序、书架顺序正确，全量建 26 个工程字节一致、中途失败回滚。缺口见 C1–C10 |
| 8 版本识别状态 | page_scan_states 7 种状态 | **基本修好** | 无对白原图超分后 needs_rescan，不再推荐导出；切回恢复；失败/取消不算完成。缺口：`scanning` 从未写入（只在 storage 常量和 page_list 显示里出现）；失败页手工补完对白后仍永远停在「重试找对白」 |
| 9 下一步提示不同步 | compute_workflow_state + 各编辑点触发 | **已修好** | 真实导出后改译文/字号/角色/页序都会退回导出；补原文后变「翻译整章」；连续输入 7 次 0 次计算，停 120 ms 算 1 次。外部改动要窗口重新激活才刷新 |
| 10 自动接续遇模态框 | PendingContinuation + _ModalWatcher | **基本修好** | show/exec 两种模态框关闭后都只执行 1 次，真实翻译确认框照常弹出，切工程/关接续/关窗都清理。缺口见 C11 |
| 11 连续关联绕过谜底 | secret_violations / 环检测，编辑器阅读器统一 | **部分修好** | 校对窗口、阅读器（含只读打开路径）的左右两侧、A→B→C、2/3/4 句环、自关联都拦，两句原子保存（`review_b/s11.py s11b.py`）。缺口见 B2 |
| 12 PSD 半透明失真 | render_page_layers 独立透明嵌字层 | **已修好** | 自写 PSD 解析器（未复用测试里的），7 种底图 × 6 场景共 42 例：原画层与原图逐字节一致，Alpha 误差 0，RGB 最大差 1/255。`review_c/t12_psd.py psd_reader.py` |
| 13 EPUB 语言写死 | normalize_bcp47 / detect_epub_metadata | **部分修好** | zh-Hans/zh-Hant/en/ja 标签正确，日漫始终 rtl。缺口见 C12 |

另外核对了 `canvas.render_page` 改成「先画到透明层再一次贴上」后的像素：不透明页普通/重叠/拟声词场景新旧版和预览 0 差异；local 嵌字气泡新旧差 1（约 100–250 像素），新版反而与预览一致；透明页修掉了旧版把 α=0/1 像素清零的问题。不算回归。（`review_c/t_render_cmp.py`）

## 三、新发现的缺陷（建议修复顺序）

### 高
- **A1 整章识别进行中按 Ctrl+Z 会破坏撤销单元。** `app.py` `_apply_history`（约 1969 行）只检查 `self.job`，没检查 `self.auto_job`。复现：5 页重识别，前 2 页完成后 Ctrl+Z → 前 2 页被还原、任务继续跑，第 3–5 页结果写进已撤销的批次；之后 Ctrl+Z 显示「没有可撤销的修改」，再做任何新编辑后第 3–5 页的旧对白永久找不回。`review_a/s3_concurrency.py` 场景 A（Claude 已读代码确认）。

### 中高
- **B1 冲突后点「保留当前草稿」会删掉别人的数据。** `chapter_review.py` `reload_current(keep_draft=True)`（约 228 行）：#5 冲突后保留草稿再保存，窗口里旧的空规则、空谜底词被当成草稿写回，B 的规则被删、谜底词清空，结果 `pairs={1:(2,'')} rules={}`。`review_b/s45.py`
- **A2 重识别后在新气泡上手打的译文，一次 Ctrl+Z 无提示全清。** 文本修改不进撤销栈，以前逐页丢，现在整章一次丢；之后任何新编辑都让重做失效。`review_a/s4_misc.py`
- **B2 主编辑器不拦谜底。** `app.py` `save_region`（约 2428 行起，提示在约 2482 行）仍是先 `update_bubble` 再提示「已自动保存（注意：铺垫句出现了谜底…）」，正是 #11 原问题的行为，与校对窗口、阅读器不一致。

### 中
- **A3 后台替换丢掉未提交的说话人/听话人输入。** 识别进行中，在某页选中未改动的 OCR 气泡，说话人框输入名字但没离开输入框，此时该页结果到达 → 气泡被替换，名字静默丢失。`s3_concurrency.py` 场景 B。拖动顶点中途被替换可能同类（未证实）。
- **B3 迁移回滚用 `os.replace(backup, path)`。** `storage.py` 约 381 行。备份之后若有其他连接写入并关闭，回滚会丢这次写入（`review_b/mig.py` 场景 5：`still present? False`）；另一连接还开着时覆盖静默失败，留下与工程同大的 `.名称.v13.bak`（场景 4）。实际回滚靠 SQLite 事务就够了。另外「自动备份」在迁移成功后立即删除，不是持久备份；迁移后 aba64b1 版代码打不开（「当前工作台不支持这个工程版本」），升级单向。
- **B4 连接级已见修订号 `_seen_review_revs` 不可靠。** `storage.py` 237/1163–1174/1473 行。同一连接任何一次 `bubbles()` 都会刷新它，直接调用 `save_review` 不带基准时 B 的规则被删（`s45.py` 最后一项）；提交遇 `database is locked` 后缓存不回滚，重试误报「已在其他窗口变更」（`review_b/s5_busy.py`）。真正起作用的是 `expected_rule/expected_pair` 比较。
- **C1–C10 导入（`page_import.py` 18–25 行的过滤词表、`discover_chapters` 200 行）**，`review_c/t07_edges.py t07_series.py`：
  - C1 某章同时有 original 和 raw → 整部导入静默跳过这一章。
  - C2 正文页名含 preview/mask/capture/thumb/temp/backup/overview 或以下划线开头会被丢掉（11 张真页只剩 07.png；全叫 capture_### 的文件夹提示「没有找到页面」）。
  - C3 作品根目录有一张 cover.jpg → 只导入这一张，章节全被忽略。
  - C4 根目录下不带下划线的 tmp58、export_20260912 被当成章节，排在 chapter_001 前面。
  - C5 中文数字章节排序错（第一、第三、第二十、第二…）。
  - C6「作品/卷/话/原图」三层嵌套找不到页面。
  - C7「01 - Start」这类章节名只能单选一章，不能批量。
  - C8 同时拖入两个章节文件夹会合并成一个工程。
  - C9 有歧义的文件夹拖进来直接拒收（只有菜单导入才弹选择框）。
  - C10 重复导入同一作品，书架追加「g1 (2)」重复章节；书架写入失败时已建工程留着但没登记。

### 低
- **A4 26 页批次里只要有 1 页被别的窗口删除，撤销报错并丢弃整条记录**，其余 25 页都无法撤销。`review_a/s5_batch_stale.py`
- **A5 关窗阻塞**：OCR 卡住时每次点关闭冻结 20 秒后拒绝关闭；`use_project` 里 `auto_job.wait()` 无超时（读代码）。
- **A6 运行中做满 200 步编辑**，仍在运行的批次被淘汰，之后几页结果成孤儿行无法撤销。
- **A7（读代码，未实测）** v13 旧工程没有 shape_manual 历史，升级前调过轮廓的 OCR 区域仍被当成可替换；用户手调的阅读顺序不受保护；重做后 reading_position 重新编号（相对顺序不变）。
- **C11 自动接续挂起任务残留**：用户自己的任务以错误框结束，关掉错误框后又弹一次翻译框。`review_c/t10b_stale.py`
- **C12 EPUB**：中文原作（只有汉字）也判成 rtl（`export_formats.py` 约 125–129 行，`_HAN_RE` 命中即 rtl）；手打译文没有语言标签就被忽略（3 句英文 + 1 句机翻中文 → 只写 zh-Hans）；中文里带「の」判成 ja；没有阅读方向设置项。`review_c/t13_epub.py`

## 四、Gemini 报告里不实或夸大的说法

- 「app.py / workflow.py 瘦身」：app.py 2768 → 2997 行，workflow.py 264 → 299 行。
- 「workbench_service.ChapterSession 供新 UI 直接复用、主窗口改为调用服务层」：`ChapterSession` 只在 `test_round2_regressions.py` 里用，app.py 没调用；主窗口走的是另一条路径（UndoManager + dialogue_service 直接接入）。
- 「538 页全部正确」：`D:\社长与酒与星星\manga\chapter_055\original\Codex 图像 2026年9月11日 20_00_04.png` 是第 1 页的中文译图，不是生肉，真正原稿 537 页（这是素材本身的问题，不要改 D 盘）。
- 「PSD 误差 0/255」：Alpha 是 0，RGB 最大差 1/255。
- 「7 种识别状态」：`scanning` 没实现。
- 「迁移前自动备份、异常回滚」：备份成功即删；回滚方式本身有风险（B3）。
- 「编辑器、阅读器统一谜底检查」：主编辑器没有（B2）。
- 「区分明确删除与不知情」：没有区分。
- 「整章识别算一步」：运行中按 Ctrl+Z 或有页面消失时不成立（A1、A4）。
- 「防止后台覆盖新编辑」：不覆盖已保存的编辑，但会丢未提交的输入（A3）。
- 「禁止切换工程」：只对 run_job 生效，自动识别期间仍能切换（界面会阻塞到当前页结束）。

## 五、测试本身的问题

- test_03 用的是 `ChapterSession`，不走 `AutoDialogueJob` 实际路径，只断言首末页，测不到 A1；「部分失败」「重复执行」「内存」都没测。
- test_02 只测服务层，没走应用里的停止和失败流程；版本切换那条只断言新版本为空，没查原版本完好。
- test_04_05 情况 B 只测直接调用接口，能过全靠调用顺序（B 保存后补一次 `p_a.bubbles()` 就漏报）；没覆盖校对窗口、删除后复活、三窗口、保留草稿。
- test_06 没测裁掉气泡上的关联、两级处理版、迁移和备份。
- test_11 没覆盖主编辑器和校对窗口。
- test_07b 读 `D:\社长与酒与星星\manga` 私有素材（skipUnless），用户要求仓库测试不得依赖私有数据。
- test_09 伪造导出 revision，没测真实导出。
- test_10 直接替换了 `translate_dialog`，测不到确认框；勾选「自动接续」会联动 `auto/after_import`，用户原来若关着会被写成开（真实 QSettings）。

## 六、注意事项

- 用户当前开着的工作台（PID 98040）是 Gemini 改动之前的代码。重启后打开任何工程都会升到 v14 且回不去，重启前建议让用户先手动复制工程。
- 不要改 D 盘素材、参考项目和用户的 .comicproj；测试不要写用户的 QSettings（参考 test_flow_tools.py 的 FakeSettings 做法）。
- 用户要求本轮不重新设计 UI、不接入 UI Moments。
