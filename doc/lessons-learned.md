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
- **PS3 基线 `EBOOT.BIN` 为 2014 汉化补丁修改版（P1-C 双锚点待纯净日文样本）**：当前 `WA2_PS3_DIR` 下的 `EBOOT.BIN` 已被中文汉化补丁覆盖（ELF `0x120d00` 存在字库扩容补丁），内嵌 `.txt` 绝大多数为字库码中文译文而非 CP932 日文原文（`hiragana_ratio≈0.00016`，67 字段 CP932 解码失败，仅 6 个附属脚本保留日文）。按 [spec.md](spec.md) §4.1 严禁使用译文定序，当前降级承载图仅保留于 `tmp/` 不入库 `resource/`；待换用未汉化的纯净日文原版 PS3 `EBOOT.BIN` 解密重跑 `extract_ps3_timeline.py` 与 `align_pc_ps3.py` 后，生成正式 `resource/pc_ps3_carrier_map.json` 并过严苛验收闸 C。
