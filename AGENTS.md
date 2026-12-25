# 白色相簿2 视觉增强版（WA2VE）内容还原补丁项目

## 项目目的

为 Steam 版《WHITE ALBUM2 Visual Enhanced》（2027-03-25 发售）制作内容还原补丁，在保留官方多语言支持、新增高清事件 CG、原生追加内容与成就系统的前提下，还原被全年龄化删改的原版成人向内容与配套剧情：

1. **本体完整还原（一期核心）**：恢复 IC / CC / Coda 中被全年龄版删除、压缩或净化改写的原版剧情、CG、立绘与语音
2. **高质量改写共存**：对语义上构成独立新写情节的全年龄改写段，以现场原生选项实现原版还原与全年龄改写共存
3. **视觉与内容忠实**：以 PC 原版数据为权威信源，绝不使用 AI 生成或补绘素材，如实接受原版与增强版的画面规格差异
4. **改动面收敛与零破坏**：仅修改还原范围内成员，不破坏官方成就、画廊解锁逻辑与无和谐的高清重绘素材
5. **可复现工程**：全链路基于只读基线（`backup/`）与声明式入库表（`resource/`）重建，配自动验收闸

---

## 工程约定

### 0. 内容忠实性原则（最高优先级）

本项目的目标是**还原**原版内容，而非二次创作：

- 禁止主观增删原版 BGM、SE、演出时序与对白
- 禁止使用 AI 生成、扩图或补绘任何成人向 CG / 立绘 / 语音素材
- 缺少依据的信息不得猜测补全，须标明「待验证」并按实机/原版证据定案
- 演出异常优先回原版核实，记录而非擅自改造

### 1. 去隐私化与跟踪文件纪律

- **跟踪文件零绝对路径**：仓库内所有被 Git 跟踪的文件（`AGENTS.md`、`README.md`、`doc/`、`tool/`、`script/`、`resource/`）一律不得出现本机绝对路径或个人用户名
- **本机信息进 `*.local.*`**：本机工程约定与工具偏好写入 `AGENTS.local.md`，本地游戏路径、素材目录与实机测试环境说明写入 `README.local.md`（均已被 `.gitignore` 忽略）；脚本读取外部素材统一经环境变量或命令行参数注入
- **跨仓库引用写远程 URL**：引用 `GalRev` 或既往还原项目时统一写 GitHub 远程地址，不写本机盘符路径

### 2. 文档同步与写法要求

任何架构、范围、格式、机制或流程变动必须同步更新对应文档：

- 产品总边界、红线、四语/画廊口径或验收闸变更 → 更新 `doc/spec.md`
- 基线推断、同厂探针与版本谱系变更 → 更新 `doc/baseline-inference.md`
- 还原范围分层、差分判定标准、接缝与共存方案变更 → 更新 `doc/restoration-plan.md`
- 已实测或发售后标定的文件格式与引擎机制 → 分别更新 `doc/file-formats.md`、`doc/engine-mechanics.md`
- 新增或修改 `resource/` 输入表 → 更新 `resource/README.md`（表结构、生产者、消费方）
- 尚未沉淀到专题文档的踩坑与待验证表现 → 记入 `doc/lessons-learned.md`，问题闭合后迁移或清理
- 文档索引变化 → 同步 `doc/README.md`

**写法硬约束**：
- 状态文档只写当前成立的结论、范围、标准与约定，不留废案与过程流水账（过程证据放 `tmp/`）
- 每个逻辑行必须整行输出，禁止按固定字符数自动换行
- 方针改动必须「产出端脚本 + 入库表 + 消费端脚本」三处同步，并配端到端内容面断言

### 3. 目录职责与临时文件管理

- `tool/`：长期复用的格式编解码、脚本解析/写回、差分与安装器模块
- `script/`：分阶段流程脚本（`scan/` 勘察、`scope/` 范围标定、`build/` 构建流水线、`checks/` 验收闸）
- `resource/`：声明式入库表（承载图、还原范围、画面/语音判定表、共存路由表、语料等）
- `backup/`：目标游戏官方只读基线（禁止写入，不入库）
- `asset/`：测试期完整产物目录（构建生成，不入库）
- `payload/`：发布期增量补丁目录（仅 `METADATA.json` 入库）
- `releases/`：最终安装包（不入库）
- `tmp/`：一次性勘察脚本、解包中间产物、草稿报告（任务结束后清理，不入库）

### 4. 脚本开发与验证规范

- **幂等性**：构建与处理脚本支持重复运行，复跑无额外改动
- **回读校验**：写入归档、修改脚本偏移或替换资源引用后必须立即回读并做结构与内容断言
- **往返与独立锚点**：遵循 [GalRev 跨引擎逆向方法论](https://github.com/Madao-1639/GalRev)，不以单一往返一致替代语义正确性检验
- **编码规范**：Python 脚本不加 Shebang；执行用 `python`（禁 `python3`）；控制台输出显式处理 UTF-8，不将非 Shift-JIS 字符强行编码进 CP932 字段
- **不将大体积二进制归档纳入 Git LFS**：所有可重建产物留在 `.gitignore` 内，避免本地 LFS 缓存膨胀

---

## 关联参考仓库

- 逆向方法论与通用引擎库：[GalRev](https://github.com/Madao-1639/GalRev)
- 全年龄识别方针参考：[Cross_Channel_Content_Restoration_Patch](https://github.com/Madao-1639/Cross_Channel_Content_Restoration_Patch)
- 演出接缝治理参考：[If_My_Heart_Had_Wings_Content_Restoration_Patch](https://github.com/Madao-1639/If_My_Heart_Had_Wings_Content_Restoration_Patch)
- 原生选项变体共存参考：[If_My_Heart_Had_Wings_Flight_Diary_Content_Restoration_Patch](https://github.com/Madao-1639/If_My_Heart_Had_Wings_Flight_Diary_Content_Restoration_Patch)

## 参考文档

- [doc/README.md](doc/README.md) — 文档索引与阅读路径
- [doc/spec.md](doc/spec.md) — 项目技术规格书（v0.1 总纲与定案边界）
- [doc/baseline-inference.md](doc/baseline-inference.md) — 还原基线推断与同厂引擎探针结论
- [doc/restoration-plan.md](doc/restoration-plan.md) — 还原范围、判定标准、接缝与共存方案
- [doc/file-formats.md](doc/file-formats.md) — PC / PS3 / STING 静态文件格式规范
- [doc/engine-mechanics.md](doc/engine-mechanics.md) — 引擎运行时机制规范（PC `WA2.exe` 实证 + WA2VE `S0` 槽位）
- [doc/lessons-learned.md](doc/lessons-learned.md) — 开放问题与未沉淀踩坑台账
- [resource/README.md](resource/README.md) — 入库表索引与数据契约
