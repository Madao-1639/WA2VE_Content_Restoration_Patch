# script/ 脚本目录规划

本目录存放项目流程脚本，按执行阶段分目录组织（通用可复用库放 `tool/`，一次性草稿放 `tmp/`）：

- `script/scan/` — 勘察与双锚点差分扫描（如 PC ↔ PS3 预对齐、同厂探针解析、发售后 VE ↔ PS3 快筛）
- `script/scope/` — 还原范围标定与语义判定表生成（产出 `resource/*_restore_scope.json`）
- `script/build/` — 幂等构建流水线（从 `backup/` + `resource/` 重建 `asset/`，并生成 `payload/`）
- `script/checks/` — 自动化验收闸（归档完整性、文本-语音-画面一致性、跨脚本接缝、变体共存、成就完整性）

所有脚本从仓库根目录执行，通过 `from tool import ...` 导入共享库；外部素材目录统一通过环境变量或 CLI 参数传入，禁止硬编码本机路径。
