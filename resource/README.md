# resource/ 数据索引

本目录存放还原流水线的**声明式输入表**（对齐承载图、范围定案、共存配置、画面/语音判定表与语料）。表是产出端脚本的产物、消费端脚本的输入；修改结构时必须同步更新产出端、消费端与本索引。

> **状态**：当前处于发售前预研阶段，已落地 `pc_ps3_carrier_map.json`（正式非降级双锚点）、`pc_ps3_restore_scope.json`、`corpus/cn/` 与 `pc_restore_asset_manifest.json`。每张表落地时在此补充字段定义、生产者与消费方。

---

## 规划中的核心入库表

| 表 | 阶段 | 用途 | 生产者 | 消费方 | 状态 |
|---|---|---|---|---|---|
| `pc_ps3_carrier_map.json` | 发售前 | PC 原版行 ↔ PS3 槽位的双锚点（语音/日文 LCS）对齐承载图 | `script/scan/align_pc_ps3.py` | `script/scope/`、`script/checks/check_pc_ps3_carrier.py` | ✅ 已落地（正式非降级双锚点，Gate C 无 `--allow-degraded` 通过） |
| `pc_ps3_restore_scope.json` | 发售前 | 本体（IC/CC/Coda）全年龄改动图谱与逐段语义定案（纯删 / 覆盖 / 独立新写共存候选） | `script/scope/build_pc_ps3_scope.py` | `script/checks/check_pc_ps3_scope.py`、发售后 VE 差分核验与计划生成 | ✅ 已落地（1,057 / 1,057 候选区间闭合） |
| `ve_carrier_map.json` | 发售后 | PC 原版行 ↔ WA2VE 槽位最终承载图（基于 PS3 基线快速校验增量） | `script/build/` | 计划生成、演出同步 | ⬜ 待发售 |
| `restore_plan.json` | 发售后 | 逐脚本精确写回计划（插入区间、删除槽、接缝归一化点） | `script/build/` | 写盘器、验收闸 | ⬜ 待发售 |
| `censor_map.json` | 发售后 | 同名图形冲突判定台账（区分和谐改画 / 裁切 / 无和谐高清重绘 / 噪声） | 图像比对 + 人工定案 | 资源写盘器、验收闸 | ⬜ 待发售 |
| `variant_routes.json` | 发售后 | 原生选项变体共存表（现场选项落点、一线一变量映射、双线隔离资源） | 人工定案 | 写盘器、变体验收闸 | ⬜ 待发售 |
| `corpus/cn/` | 发售前/后 | 还原区间中文语料（面向 VE 缺失 H 段的中文覆盖，逐行附日文原文核对） | `script/scope/extract_restore_corpus.py` | `script/checks/check_p2_wrapup.py`、多语言文本构建、内容面闸 | ✅ 已落地（53 剧本 / 785 区间 / 6,216 行；CK 占位符 0） |
| `pc_restore_asset_manifest.json` | 发售前 | PC 原版还原区间素材闭环清单（3,416 语音存在性 + CG/BG/BGM/SE 归档归属与状态） | `script/scope/build_restore_asset_manifest.py` | `script/checks/check_p2_wrapup.py`、素材写盘与发布前缺失审计 | ✅ 已落地（语音 3,416/3,416，CG/BG 155 事件，BGM/SE 61 事件） |

---

## 已落地表结构

### `pc_ps3_restore_scope.json`

- **生产者**：`script/scope/build_pc_ps3_scope.py`（消费 `tmp/diff_packets/index.json`、`tmp/diff_packets/<sid>.json` 与 `tmp/p2b_shards/{S,R}*_verdicts.json`，幂等复跑；同时生成 `tmp/p2_semantic_scope_report.md` 供人工审阅）。
- **消费方**：`script/checks/check_pc_ps3_scope.py` 自动化验收闸；发售后 VE 差分核验、还原计划与共存路由生成。
- **顶层字段**：`meta`（`schema`、`inputs`、187 共同剧本 = 83 零差异 + 104 候选的计数、`blocks_total`/`restore_blocks_total`/`restore_scripts_total`、`blocks_by_kind`/`blocks_by_verdict`/`blocks_by_action`、`chapters` 分章统计、`restore_media_totals`、`verdict_action_map` 与封闭枚举清单）、`zero_diff_scripts`（83 个零差异剧本编号）与 `scripts`（104 个候选剧本，按剧本编号索引）。
- **单剧本字段**：`chapter`、`pc_rows`、`ps3_rows`、`blocks_total`、`verdict_counts`、`restore_blocks`、`restore_pc_rows`、`restore_media`（去重后的 `voices` / `cg_or_bg_events` / `bgm_se_events` 汇总）与 `blocks[]`。
- **块字段**：`block_index`、`kind`（`voice_match_diff`/`diff_gap`/`pc_only`/`ps3_only`）、`pc_row_range`、`ps3_row_range`、`pc_row_count`、`ps3_row_count`、`verdict`、`censor_category`、`action`、`confidence`、`rationale`、`restore_required`；仅需还原区间（`pure_delete`/`overwrite_censor`/`coexist_candidate`/`relocated_or_partial`）附带 `pc_media`（PC 侧 `voices`、`cg_or_bg_events`、`bgm_se_events` 引用清单）。
- **语义与枚举约束**：`verdict` 封闭 7 类且 `action` 严格映射；覆盖全部 1,057 个候选区间、零重复零遗漏；需还原区间非零且 IC / CC / Coda 三章均有覆盖；表内零本机绝对路径。

### `pc_ps3_carrier_map.json`

- **生产者**：`script/scan/align_pc_ps3.py`（消费 `tmp/pc_ee_timeline.json` 与 `tmp/ps3_jp_timeline.json`，即日文原版 PS3 v1.00 真值时间线；同步输出审阅报告 `tmp/pc_ps3_jp_align_report.md`）。
- **消费方**：`script/scope/` 语义判定与后续还原范围标定；`script/checks/check_pc_ps3_carrier.py` 验收闸 C 校验（正式表需在非降级模式下通过，`degraded == false` 且 `ps3_text_available == true`）。
- **顶层字段**：`meta`（`schema`、剧本计数与 `common_scripts`/`pc_only_scripts`/`ps3_only_scripts`、`ps3_text_available`、`degraded`、`degraded_reason`、`alignment_method`、`counts` 与字段说明）与 `scripts`（按剧本编号索引）。
- **单剧本字段**：`pc_rows`、`ps3_rows`、`anchor_count`、`voice_anchor_count`、`text_anchor_count`、`content_suspect`、`content_suspect_count`、`relocated_hits_count`、`blocks[]`。
- **块字段**：`kind`（`match`/`pc_only`/`ps3_only`/`diff_gap`）、`pc_range`（半开 `[r0, r1)`）、`ps3_range`（半开 `[k0, k1)`）、`anchor_basis`（`voice`/`voice+text`/`text`/`none`）、`content_suspect`、`suspect_pairs`、`relocated_hits`。
- **对齐约束**：`blocks` 对两侧 `[0, rows)` 连续无重叠无空洞；`match` 两侧等长且 >0；`pc_only` 仅 PC 非空；`ps3_only` 仅 PS3 非空；`diff_gap` 两侧均非空。

### `corpus/cn/`

- **生产者**：`script/scope/extract_restore_corpus.py`（消费 `resource/pc_ps3_restore_scope.json`、`tmp/pc_ee_timeline.json` 与 `tmp/pc_ee_cn_timeline.json`；幂等复跑，自动清理输出目录内多余的旧剧本文件）。
- **消费方**：`script/checks/check_p2_wrapup.py` 自动化验收闸；后续多语言文本构建与内容面验收闸。
- **目录结构**：`index.json`（索引与统计）+ 53 个 `<script_id>.json`（每个需还原剧本 1 个文件，仅含该剧本 `restore_required == true` 区间的 PC 原版行）。
- **`index.json` 字段**：`schema`（`wa2_restore_corpus_index/v1`）、`meta`（`generator`、`inputs`、`script_count`、`block_count`、`row_count`、非空 `text_jp`/`text_cn`/`speaker_jp`/`speaker_cn` 统计、`row_kind_counts`、`verdict_counts`、`unmapped_ck_row_count`、`unmapped_ck_rows`、`field_notes`）与 `scripts`（按剧本编号索引 `file`/`chapter`/`block_count`/`row_count`）。
- **单剧本文件字段**：`schema`（`wa2_restore_corpus_script/v1`）、`script_id`、`chapter`、`block_count`、`row_count`、`rows[]`；每行固定字段为 `block_index`、`verdict`、`action`、`row_idx`、`kind`、`speaker_jp`、`text_jp`、`speaker_cn`、`text_cn`、`voice`、`has_unmapped_ck`。
- **数据约束**：剧本集合 / 区间数 / 总行数与 `pc_ps3_restore_scope.json` 严格一致（当前 53 剧本、785 区间、6,216 行）；行按 `(block_index, row_idx)` 升序；`text_jp` 非空的行其 `text_cn` 必须非空；`has_unmapped_ck` 标记任一会话/文本字段含 `[CK:...]` 未解码占位符；全表零本机绝对路径。

### `pc_restore_asset_manifest.json`

- **生产者**：`script/scope/build_restore_asset_manifest.py`（消费 `resource/pc_ps3_restore_scope.json`、`tmp/pc_ee_timeline.json` 与只读 PC EE 目录；EE 目录经 `--ee-dir` 或环境变量 `WA2_ORIG_DIR` 注入，复用 `tool/leafpak.py` 只读扫描全部 KCAP/LAC0 归档；幂等复跑，并同步输出审计报告 `tmp/p2_corpus_and_asset_audit.md`）。
- **消费方**：`script/checks/check_p2_wrapup.py` 自动化验收闸；发售后的素材写盘与缺失审计。
- **顶层字段**：`schema`（`wa2_pc_restore_asset_manifest/v1`）、`meta`（`generator`、`inputs`、`archive_inventory` 归档格式与成员数、`counts` 汇总统计、`status_definitions`、`char_archive_note`）、`voices[]`、`missing_voices[]`、`cg_bg_events[]`、`bgm_se_events[]` 与 `scripts`（53 个还原剧本逐剧本素材索引）。
- **语音项字段**：`voice`（文件名）、`present`、`archives`（`VOICE.PAK` / `IC/VOICE.PAK` 命中归属）、`scripts`、`block_count`；要求 3,416 条去重语音与 scope 100% 一致且缺失数为 0。
- **事件项字段**：`event_id`、`kind`、`fn`、`params`（含 `raw_args` 与解析出的 CG/BG/BGM/SE 编号、变体、淡入等参数）、`status`（`resolved` 直接命中归档成员 / `control_only` 纯清屏、停止、淡出、音量或等待控制 / `unresolved` 动态参数或间接表编号待人工复核）、`matched_members`、`archives`、`occurrences`、`scripts`、`block_refs`、`resolution_note`，动态变体另附 `candidate_members`，BG 另附 `time_modes`。
- **单剧本索引字段**：`chapter`、`restore_blocks`、`voices`、`cg_bg_event_ids`、`bgm_se_event_ids`、`status_counts`。
- **数据约束**：语音集合与 `pc_ps3_restore_scope.json` 的 3,416 条去重语音严格一致且零缺失；53 个还原剧本 100% 覆盖；事件状态为封闭枚举；表内零本机绝对路径（EE 目录不写入表）。

---

## 约定

- **构建输入自包含**：除一次性导入脚本外，构建流水线只读 `backup/` 与 `resource/`，不隐式依赖仓库外绝对路径。
- **不存派生缓存**：可由主表与只读基线实时重建的装载形态不重复入库，防止副本静默漂移。
- **表结构先于脚本落地**：新增任何判定表须先登记在本文件，明确字段语义、唯一生产者与全部消费方。
