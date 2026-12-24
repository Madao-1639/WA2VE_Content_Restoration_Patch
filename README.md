# 白色相簿2 视觉增强版（WA2VE）内容还原补丁

为将于 2027 年 3 月 25 日发售的 Steam 版[《WHITE ALBUM2 Visual Enhanced》](https://store.steampowered.com/app/4803230/)（AppID `4803230`）制作**内容还原补丁**，在保留官方多语言支持、全新绘制插画与粉丝期待场景图、原生追加内容及成就系统的前提下，完整还原被全年龄化删改的 PC 原版（18+）成人向内容与配套剧情。

> **当前阶段：发售前预研与规格规划（`v0.0.1-dev`）**
> 本作尚未发售，仓库目前**不包含**任何 WA2VE 游戏文件。当前已完成初版技术规格书（[doc/spec.md](doc/spec.md)）、SDD 阶段实施规划（[doc/restoration-plan.md](doc/restoration-plan.md)）与 PC / PS3 / STING 只读格式解析库；发售前预研将在独立分支 `pre-release/*` 上推进，待 2027-03-25 发售后转入 `ve/*` 实机标定与构建。
>
> **合规声明**：本补丁仅供已购买正版游戏的用户使用，仓库与发布物均不包含任何受版权保护的游戏本体文件、CG、立绘或音频素材。

---

## 核心原则与边界（详见 [doc/spec.md](doc/spec.md)）

1. **本体先行**：一期聚焦《WHITE ALBUM2》本体（IC / CC / Coda）完整还原；《Mini After Story》、场景回想扩展、全局开关与远期插件宿主列为后续待办。
2. **内容忠实性（最高优先级）**：所有还原内容以 PC 原版为唯一权威信源，**绝不使用 AI 生成、补绘、超分或去码素材**；优先原图直出交引擎渲染，仅当目标引擎硬要求固定尺寸时采用传统确定性算法（非 AI）等比适配。
3. **语义判读与现场选项共存**：1:1 改写、压缩概述与纯缝合料统一以原版覆盖；对语义上构成独立新写情节的高质量全年龄改写段，以**现场插入原生选项**实现原版还原与全年龄原生共存（一线一变量、成就/画廊归属各自分支）。
4. **分区不对称演出对齐**：非删改区保留 VE 原生演出（含 Motion Portrait 与新增粉丝期待场景图）；还原区忠实还原 PC 原版演出；接缝边界做最小必要在屏状态归一化。
5. **不做全篇汉化**：VE 自带官方多语言；一期仅对还原区间交付**简体中文**（复用既有社区汉化语料，暂不修订）与**原版日文**，繁中/英文模式一期统一回退原版日文，确保零空槽、零崩溃。
6. **补丁生效机制阶梯**：发售后按 `Tier 1 原生文件加载 → Tier 2 脚本层注册/路由修改 → Tier 3 DLL 注入 → Tier 4 EXE 静态修改` 逐级实测，改动面最小优先。

---

## 参与协作与分支策略

欢迎对逆向工程、剧本语义判读、语料核对或实机验收有兴趣的志愿者参与共建！开始前请先阅读：

- [doc/spec.md](doc/spec.md) — 技术规格书（总边界、红线、口径与验收闸）
- [doc/restoration-plan.md](doc/restoration-plan.md) — SDD 实施规划、里程碑拆解、分支策略与可认领方向
- [AGENTS.md](AGENTS.md) — 工程规范、去隐私化纪律与文档同步规则

### 分支约定
- `main`：稳定契约与已验收基线分支（规格、规划、通用库与通过门禁的入库表）。
- `pre-release/*`：发售前预研执行分支（如 `pre-release/pc-ps3-baseline`），用于 PC 原版 ↔ PS3 版全量对齐与引擎探针研究。
- `ve/*`：2027-03-25 发售后的引擎标定、构建与实机验收分支。

### 隐私与提交纪律
- 跟踪文件内禁止出现本机绝对路径或个人用户名；本地游戏路径统一写在 `.gitignore` 忽略的 `README.local.md` 中，脚本通过环境变量或 CLI 参数读取外部目录。
- 禁止提交任何游戏原始归档、图片、音频或解包中间产物（`backup/`、`asset/`、`tmp/`、`releases/` 均已忽略）。

---

## 目录结构

```text
├── AGENTS.md           项目工程约定与开发规范
├── README.md           本文件（公开项目说明）
├── VERSION             版本号（唯一来源）
├── doc/                规格书、基线推断、实施规划与文件格式规范（见 doc/README.md）
├── resource/           声明式输入表（承载图、范围定案、共存表、语料等，见 resource/README.md）
├── tool/               长期复用的格式解析、脚本处理与安装器库
│   ├── leafpak.py      PC 原版 Leaf KCAP / LAC0 只读解析库
│   ├── ps3dar.py       PS3 版 WA2 DAR / 分块 ELZMA 只读解析库
│   └── stingpck.py     STING / AQUAPLUS 三代 PCK / SDAT 只读解析库
├── script/             勘察、范围标定、构建流水线与验收闸脚本（见 script/README.md）
├── backup/             目标版本只读基线（本地目录，不进 Git）
├── asset/              测试期完整交付产物（构建生成，不进 Git）
├── payload/            发布期增量补丁产物（构建生成，不进 Git）
├── releases/           发布安装包产物（构建生成，不进 Git）
└── tmp/                临时草稿与一次性取证脚本（不进 Git）
```

---

## 方法论与关联参考项目

本项目延续并复用以下既有项目的跨引擎逆向方法论、全年龄差分判读体系、演出接缝治理与原生选项变体共存经验：

- [GalRev](https://github.com/Madao-1639/GalRev) — 跨引擎逆向方法论与工具库
- [Cross_Channel_Content_Restoration_Patch](https://github.com/Madao-1639/Cross_Channel_Content_Restoration_Patch) — 全年龄处理识别方针与就地插入接线
- [If_My_Heart_Had_Wings_Content_Restoration_Patch](https://github.com/Madao-1639/If_My_Heart_Had_Wings_Content_Restoration_Patch) — 演出接缝处理、图形面/演出面同步
- [If_My_Heart_Had_Wings_Flight_Diary_Content_Restoration_Patch](https://github.com/Madao-1639/If_My_Heart_Had_Wings_Flight_Diary_Content_Restoration_Patch) — 原生选项变体共存、一线一变量与跨脚本接缝检验
