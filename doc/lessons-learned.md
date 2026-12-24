# 问题记录与开放台账

本文件只记录两类条目：
1. 尚未解决、待样本或实机验证的开放问题与异常表现；
2. 零散且暂不适合归入专题文档的经验教训。

问题关闭且判据沉淀到专题文档（`doc/baseline-inference.md`、`doc/restoration-plan.md`、`doc/file-formats.md`、`doc/engine-mechanics.md` 等）后，应立即从此台账清理对应条目，保持只含活项。

---

## 开放待验证项

- **WA2VE 真实引擎归属**：当前首选假设为 STING/AQUAPLUS 主机移植系（同《WHITE ALBUM》Steam 版 `.pck`/`.sdat`），待 2027-03-25 发售当天通过实机文件结构与二进制标定落锤。
- **WA2VE 是否收录《Mini After Story》**：官方目前仅公开收录历代广播剧 CD 与小说，未明确列出 MAS；待发售后确认，暂不纳入一期本体范围。
- **原版静态素材与动态立绘（Motion Portrait）接缝表现**：若 WA2VE 继承 PS3 的 Motion Portrait，原版 H 场景静态 CG/立绘切入切出时的清屏与过渡机制需在发售后实机验证。
- **P2 语义范围表的人工终审挂起项**：`resource/pc_ps3_restore_scope.json` 已完成日文原版 PS3 真值交叉复核与清洗；2 处独立新写共存候选（`1012_030#52`、`2511#14`）的声明式选项规格（`resource/pc_ps3_variant_spec.json`，状态 `draft_pending_maintainer_approval`）与 39 处 `relocated_or_partial` 逐行防重落点审计表（`resource/pc_ps3_relocation_audit.json`，39/39 闭合）已产出，选项文案与逐条落点仍待维护者终审拍板。
- **`align_pc_ps3.py` 的 `content_suspect` 阈值与精确差分互补**：`align_pc_ps3.py` 的 `low_text_similarity`（默认 `0.85`）用于承载图快速初筛，会放过“句子骨架相同、仅替换少量关键词”的轻量净化（例如 `1010_030` 中 `シャンペン→発泡飲料`）；实际语义判读范围必须消费精确文本差分全集（而不仅消费 `content_suspect=true`）。
