# resource/ 数据索引

本目录存放还原流水线的**声明式输入表**（对齐承载图、范围定案、共存配置、画面/语音判定表与语料）。表是产出端脚本的产物、消费端脚本的输入；修改结构时必须同步更新产出端、消费端与本索引。

> **状态**：当前处于发售前预研阶段，尚未生成正式入库表。每张表落地时在此补充字段定义、生产者与消费方。

---

## 规划中的核心入库表

| 表 | 阶段 | 用途 | 生产者 | 消费方 | 状态 |
|---|---|---|---|---|---|
| `pc_ps3_carrier_map.json` | 发售前 | PC 原版行 ↔ PS3 槽位的双锚点（语音/日文 LCS）对齐承载图 | `script/scan/align_pc_ps3.py` | `script/scope/` | ⬜ 脚本与闸已就绪；待纯净日文 PS3 `EBOOT.BIN` 补齐后生成正式表 |
| `pc_ps3_restore_scope.json` | 发售前 | 本体（IC/CC/Coda）全年龄改动图谱与逐段语义定案（纯删 / 覆盖 / 独立新写共存候选） | `script/scope/` | 发售后 VE 差分核验、计划生成 | ⬜ 待构建 |
| `ve_carrier_map.json` | 发售后 | PC 原版行 ↔ WA2VE 槽位最终承载图（基于 PS3 基线快速校验增量） | `script/build/` | 计划生成、演出同步 | ⬜ 待发售 |
| `restore_plan.json` | 发售后 | 逐脚本精确写回计划（插入区间、删除槽、接缝归一化点） | `script/build/` | 写盘器、验收闸 | ⬜ 待发售 |
| `censor_map.json` | 发售后 | 同名图形冲突判定台账（区分和谐改画 / 裁切 / 无和谐高清重绘 / 噪声） | 图像比对 + 人工定案 | 资源写盘器、验收闸 | ⬜ 待发售 |
| `variant_routes.json` | 发售后 | 原生选项变体共存表（现场选项落点、一线一变量映射、双线隔离资源） | 人工定案 | 写盘器、变体验收闸 | ⬜ 待发售 |
| `corpus/cn/` | 发售前/后 | 还原区间中文语料（面向 VE 缺失 H 段的中文覆盖，逐行附日文原文核对） | 语料对齐/校订 | 多语言文本构建、内容面闸 | ⬜ 待准备 |

---

## 已落地表结构

### `pc_ps3_carrier_map.json`

- **生产者**：`script/scan/align_pc_ps3.py`（消费 `tmp/pc_ee_timeline.json` 与 `tmp/ps3_timeline.json`）。
- **消费方**：`script/scope/` 语义判定与后续还原范围标定；`script/checks/check_pc_ps3_carrier.py` 验收闸 C 校验。
- **顶层字段**：`meta`（`schema`、剧本计数与 `common_scripts`/`pc_only_scripts`/`ps3_only_scripts`、`ps3_text_available`、`degraded`、`degraded_reason`、`alignment_method`、`counts` 与字段说明）与 `scripts`（按剧本编号索引）。
- **单剧本字段**：`pc_rows`、`ps3_rows`、`anchor_count`、`voice_anchor_count`、`text_anchor_count`、`content_suspect`、`content_suspect_count`、`relocated_hits_count`、`blocks[]`。
- **块字段**：`kind`（`match`/`pc_only`/`ps3_only`/`diff_gap`）、`pc_range`（半开 `[r0, r1)`）、`ps3_range`（半开 `[k0, k1)`）、`anchor_basis`（`voice`/`voice+text`/`text`/`none`）、`content_suspect`、`suspect_pairs`、`relocated_hits`。
- **对齐约束**：`blocks` 对两侧 `[0, rows)` 连续无重叠无空洞；`match` 两侧等长且 >0；`pc_only` 仅 PC 非空；`ps3_only` 仅 PS3 非空；`diff_gap` 两侧均非空。

---

## 约定

- **构建输入自包含**：除一次性导入脚本外，构建流水线只读 `backup/` 与 `resource/`，不隐式依赖仓库外绝对路径。
- **不存派生缓存**：可由主表与只读基线实时重建的装载形态不重复入库，防止副本静默漂移。
- **表结构先于脚本落地**：新增任何判定表须先登记在本文件，明确字段语义、唯一生产者与全部消费方。
