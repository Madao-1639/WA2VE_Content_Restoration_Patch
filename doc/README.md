# 文档索引

本目录存放《白色相簿2 视觉增强版（WA2VE）》内容还原补丁的技术文档。

状态图例：✅ 已确认 ／ ⚠️ 合理推断（待发售后核实） ／ ❓ 未知

---

## 阅读路径

| 目的 | 先读 |
|---|---|
| **了解项目总边界、最高红线、定案口径与验收闸（总纲）** | [spec.md](spec.md) |
| 了解 WA2VE 的版本谱系、基线判断与同厂引擎探针实测结论 | [baseline-inference.md](baseline-inference.md) |
| 了解还原范围分层、差分判定标准、演出接缝与变体共存方案 | [restoration-plan.md](restoration-plan.md) |
| 查看已实测的 PC / PS3 / STING 静态文件格式与字节布局 | [file-formats.md](file-formats.md) |
| 查看已实证的引擎运行时机制（派发表、状态机、存档与变量持久化） | [engine-mechanics.md](engine-mechanics.md) |
| 查看尚未归入专题文档的开放问题与踩坑记录 | [lessons-learned.md](lessons-learned.md) |
| 查看声明式输入表与数据契约 | [resource/README.md](../resource/README.md) |

---

## 文档清单

| 文档 | 写什么（不写什么） | 状态 |
|---|---|---|
| [spec.md](spec.md) | **初版总规格书（v0.1）**：范围与不做边界、最高红线、解耦契约、判定规范、四语与中文口径、交付与验收闸、修订条件 | ✅ 已定案 |
| [baseline-inference.md](baseline-inference.md) | WA2 历史版本谱系、WA2VE 剧本与引擎基线判断、同厂探针（WA1 Steam）实测事实、开源格式线索、预研素材清单。*不写*具体写盘方案 | ✅ 已建立 |
| [restoration-plan.md](restoration-plan.md) | 还原目标、范围分层、差分形态与语义判定标准、演出接缝治理、原生选项共存方案、阶段路线图与远期待办。*不写*字节级格式定义 | ✅ 已建立 |
| [lessons-learned.md](lessons-learned.md) | 尚未沉淀到专题文档的待验证项与踩坑台账。问题闭合并沉淀后及时清理 | ✅ 已建立 |
| [file-formats.md](file-formats.md) | 静态文件格式与字节布局（PC 原版 `KCAP`/`LAC0`/`LSCR`、PS3 `DAR`/`ELZMA`、STING `PCK`/`SDAT`/`.mes.bin`；发售后增补 WA2VE 卷） | ✅ 已建立 |
| [engine-mechanics.md](engine-mechanics.md) | 运行时引擎机制（PC 原版 `WA2.exe` 派发表、`EroMode`/`NevelMode`、持久化分层与存档；发售后增补 WA2VE 卷） | ✅ PC 卷已实证 / WA2VE 卷待 S0 |
| `acceptance-criteria.md` | 机检基线与全量验收清单 | ⬜ 待进入构建期建档 |

---

## 文档写法约定

- 状态文档只写当前成立的结论、范围、标准与约定，不写过程流水账与废案（一次性证据放 `tmp/`，不提交）。
- 跟踪文档内禁止出现本机绝对路径；本机素材路径与环境细节统一写在 `README.local.md`。
- 逻辑行整行输出，禁止按固定字符数自动换行。
- 跨引擎通用逆向方法论以 [GalRev](https://github.com/Madao-1639/GalRev) 为上游参考；本作特有标定值必须以自身样本验证落锤。
