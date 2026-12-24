# 问题记录与开放台账

本文件只记录两类条目：
1. 尚未解决、待样本或实机验证的开放问题与异常表现；
2. 零散且暂不适合归入专题文档的经验教训。

问题关闭且判据沉淀到专题文档（`doc/baseline-inference.md`、`doc/restoration-plan.md`、`doc/file-formats.md`、`doc/engine-mechanics.md` 等）后，应立即从此台账清理对应条目，保持只含活项。

---

## 开放待验证项

- **WA2VE 真实引擎归属**：当前首选假设为 STING/AQUAPLUS 主机移植系（同《WHITE ALBUM》Steam 版 `.pck`/`.sdat`），待 2027-03-25 发售当天通过实机文件结构与二进制标定落锤。
- **WA2VE 是否收录《Mini After Story》**：官方目前仅公开收录历代广播剧 CD 与小说，未明确列出 MAS；待发售后确认，暂不纳入一期本体范围。
- **PS3 版与 PC 原版在 H 场景前后的「挪位对白」分布**：待 PC/PS3 样本到位后全量扫描，重点核查将 H 段核心心理描写摘入过渡段的区间数量与形态。
- **原版静态素材与动态立绘（Motion Portrait）接缝表现**：若 WA2VE 继承 PS3 的 Motion Portrait，原版 H 场景静态 CG/立绘切入切出时的清屏与过渡机制需在发售后实机验证。
- **PS3 基线 `EBOOT.BIN` 为 2014 汉化补丁修改版（当前采用中文 1:1 对齐路线，日文原版样本待后续补充）**：当前本地 PS3 样本内嵌 `.txt` 为字库码中文译文而非 CP932 日文（`.bnr` 保留原始 PS3 剧本结构）。由于 PC `ck-gal.pak` 与 `script.pak` 全部 187 个剧本的 `.bnr` 与 `.txt` 字段数 100% 严格一一对应，且双边码表均已高覆盖率解出（PC `99.98%`、PS3 `99.98%`，语音锚定等长行一致率 `99.43%`），当前以 `script/scan/solve_glyph_tables.py` 与 `script/scan/build_cn_diff_packets.py` 走中文 1:1 缩小候选差异区间 + 语义判读路线推进；若后续取得未汉化的日文原版 PS3 `EBOOT.BIN`，可直接复用 `extract_ps3_timeline.py` 与 `align_pc_ps3.py` 补跑日文双锚点承载图校验。
