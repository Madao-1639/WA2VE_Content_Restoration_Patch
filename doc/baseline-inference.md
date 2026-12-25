# 还原基线推断与同厂引擎探针

本文档收敛《WHITE ALBUM2 Visual Enhanced》（2027-03-25 发售）发售前的基线判断、版本谱系证据与同厂 Steam 移植样本实测结论。遵循 [GalRev 跨引擎逆向方法论](https://github.com/Madao-1639/GalRev)「同引擎样本用于提出假设，自身样本用于定案」：所有推断项在发售后须回到 WA2VE 自身样本逐一验证。

---

## 一、公开情报事实 ✅

来源：周刊 Famitsu No.1977（2026-12-24）与 Steam 官方商店页（[AppID `4803230`](https://store.steampowered.com/app/4803230/)）。

- **发售日期、平台与发行方**：2027 年 3 月 25 日，登陆 Nintendo Switch（日本）与 PC / Steam（全球同步）；Steam 商店页标明开发商与发行商均为 AQUAPLUS（Yuke's 子公司）。
- **多语言支持**：Steam 版首次官方支持日语、英语、简体中文、繁体中文。
- **视觉升级与新增插画**：除全新绘制的事件插画外，商店页明确收录「粉丝希望以插画呈现的场景图」以及周边插画——这意味着**原本无事件 CG 的非删改剧情段也会新增事件 CG 演出指令**。
- **追加内容规模**：商店页明确收录此前发售或发放的 **2 部追加剧情作品、5 部广播剧 CD 及 9 部小说**（白 2 历代官方追加剧情恰好为《不倶戴天の君へ》与《Mini After Story》两部，MAS 收录概率极高，待具体收录目录实证）。
- **评级背景**：Switch 与全年龄 Steam 同步发行意味着本体必然执行全年龄评级标准（参考 PS3 版为 CERO D），原版 18+ 成人向内容不会原生保留。

---

## 二、WA2 历史版本谱系 ✅

| 版本 | 发售年份 | 平台 | 分级 | 核心特征 |
|---|---|---|---|---|
| PC 序章（IC） / 终章（CC + Coda） / 完整整合版 | 2010–2011 | Windows | 18+ | 完整原版剧本与成人向内容；静态立绘；1280×720；Leaf 自研 32 位引擎（`KCAP` / `LAC0` `.pak`）。 |
| PS3 / PSV《WHITE ALBUM2 幸せの向こう側》 | 2012–2013 | PS3 / PSV | CERO D（全年龄） | 官方首次将 IC + CC + Coda 统一整合；全面删改 H 场景并调整前后衔接；引入 Motion Portrait 动态立绘；追加《不倶戴天の君へ》（浮气线后续）与部分广播剧/数字小说。 |
| PC《Mini After Story》 | 2014 | Windows | 衍生后日谈 | 雪菜 TE（`6101`–`6104`）与和纱 TE（`6001`–`6005`）两线后日谈，共 9 脚本 / 1,695 行 / 1,066 语音；`EE_SP` 实测无 `EroMode`、无 H CG（仅 4 张全年龄事件 CG），但对白层存在 52 行高风险性事/前戏暗示与 42 行中风险段落，**不在 2012 PS3 版中**。 |
| PC《EXTENDED EDITION》 | 2018 | Windows | 18+（本体） | 拆分为两个独立程序：旧整合版本体（与 2011 整合版几乎未改）+ `Special Contents`（228 脚本，`LFScriptFuncEx.fnc` 已扩至 116 条含主机 `Trophy` 等函数；收录 MAS 9 脚本、PS3《不倶戴天の君へ》10 脚本、9 部数字小说 30 脚本、6 部纯音频广播剧 `BGM_080`–`BGM_085` 与 125 条主角系统语音 WAV）。 |

---

## 三、WA2VE 还原基线判断

### 1. 剧本基线判断 ⚠️ 待实机核验假说（`H1 > H2`）

**竞争假说**：
- **假说 H1（首选，高置信度）**：WA2VE 内容清单对标 2018 EE（含追加剧情、广播剧与小说），但**本体剧情（IC / CC / Coda）直接沿用 2012 PS3/PSV《WHITE ALBUM2 幸せの向こう側》的全年龄剧本**，再叠加新增绘制 CG（及周边插画）演出位点与多语言文本表。
- **假说 H2（低概率风险假说，不排除）**：开发组基于 2018 EE 18+ 本体重新执行全年龄裁剪与过渡改写，不沿用 PS3/PSV 既有全年龄改写段。

支撑 `H1 > H2` 的依据与风险预案：
1. **厂商路径依赖**：AQUAPLUS/Leaf 在 2018 年 PC `EXTENDED EDITION` 甚至未重新整合原版主程序，直接复用既有稳定版本拼装发售；对已有成熟且通过主机 CERO D 审查、并已重配过渡语音的 PS3 全年龄本体，重新推倒重做的商业动机极低。
2. **同厂移植先例**：2023 年 Steam 发售的《WHITE ALBUM: Memories like Falling Snow》正是完整继承 PS3 全年龄重制版移植到 PC。
3. **`S1` 快速验证锚点与 H2 兜底**：发售当天在 `S1` 抽查 `1012_030`（PS3 独有雪菜信语音 `1012_9020..9023`）与 `2511`（PS3 独有麻理新语音 `2511_9101..9107`）即可快速定案 H1 / H2。即使命中 H2，得益于双层解耦设计，PC 原版权威语料（`resource/corpus/cn/`）与素材清单（`resource/pc_restore_asset_manifest.json`）仍可直接复用，仅需重跑 `PC ↔ VE` 差分对齐。
4. **已知衍生变量（MAS 与广播剧）**：`EE_SP` 只读实证确认 MAS（9 脚本 / 1,695 行）不含 `EroMode` 与任何成人向 CG（仅 4 张全年龄事件 CG：`v400000`/`v400100`/`v400200`/`v400300`），但全量对白审计检出 **52 行高风险**（集中于 `6001` 淋浴/翌朝、`6002` r1、`6003` r25–26、`6101` 晨间前戏、`6102` 酒店事后暗示）与 **42 行中风险**（公共深吻、黄段子），发售后 `S1` 优先核验上述簇即可锁定全年龄删改范围；6 部广播剧在 `EE_SP` 中均为纯音频特典（《幸せの日～ベッドの上の物語～》= `VD06` / `BGM_085`，5 轨共 32.1 分钟，无脚本与对白行），若发售后确认 WA2VE 移除该部音频特典，连同 MAS 一并归入远期待办（Future Work），不阻塞一期本体还原。

### 2. 引擎与封装基线判断 ⚠️ 待发售后第一时间标定

通过对 WA2 PS3 实体镜像（`BLJM60571`）与 WA1 2023 Steam 版的交叉实测，明确区分出 AQUAPLUS 旗下两套独立移植管线：PS3 版 WA2 采用的是 **AQUAPLUS 自家 Leaf 衍生主机引擎**（`DAR` 归档 + `EBOOT` 内嵌分块 `ELZMA` + `.bnr`/`.txt` 脚本），而 2023 年 WA1 Steam 版采用的是 **STING 主机移植引擎**（20B 段头 `.pck`/`.sdat` + `.mes.bin` 脚本 + 按语言分目录）。据此，WA2VE 发售后的引擎形态按概率排列如下：

| 候选级别 | 引擎形态 | 依据与影响 |
|---|---|---|
| **候选 A** | **AQUAPLUS / STING 现代多平台移植引擎**（同 WA1 2023 Steam 版 `.pck`/`.sdat`/`.tex`） | 已验证支持 Motion Portrait、FFmpeg MP4 视频与按语言分目录（`ENG/` 等），且易扩展至 Switch + Steam 四语。若命中，可直接复用 `tool/stingpck.py` 与既有 STING 工具链。 |
| **候选 B** | **WA2 PS3 Leaf 衍生引擎现代化移植**（保留 `.bnr`/`.txt` 逻辑与新版容器） | WA2 PS3 自身已将 IC/CC/Coda 完整跑通在 Leaf 衍生主机引擎上，若 AQUAPLUS 直接基于 PS3/PSV 工程做高清化与多语言表扩展，剧本逻辑高度同源。 |
| **候选 C** | **Unity 或 Yuke's 侧现代跨平台框架** | AQUAPLUS 并入 Yuke's 后存在改换统一跨平台框架的可能（如 2025 `ToHeart` 3D 重制）。若命中，发售后转向 Unity 资产/脚本逆向。 |
| **基本排除** | **2010 PC 原版 32 位 Leaf 引擎（`KCAP`/`LAC0`）** | 原引擎无 Switch 支持、原生 CP932 窄字节且依赖过时 DirectShow 视频管线，不适配 2027 年 Switch + Steam 四语同步发行。`KCAP`/`LAC0` 仅用于提取 PC 原版权威素材。 |

**待实机核验的 PV 观感假说**：社区对 2026-12-24 宣传 PV 的观感指出实机片段未见 PS3/PSV 动态立绘（Motion Portrait）、历代周边情节插画可能直接作为事件 CG 纳入正篇、且 Switch 日版不含官方中文而 Steam 版支持四语。上述观察均保持「待 `S0` 实机核验假说」口径：若发售后确无动态立绘，立绘接缝将简化为常规静态图层处理；Steam 独有四语亦倾向指向语言目录/包解耦的现代移植框架，而非原封未动的 2010/2018 窄字节老引擎。

**工程结论**：发售前一切工作严格划分**引擎无关层**（PC ↔ PS3 脚本差分、语义判定、语料与资源映射）与**引擎适配层**（待 2027-03-25 实测标定）；同时已完成 PC `KCAP`/`LAC0`（`tool/leafpak.py`）、PS3 `DAR`/`ELZMA`（`tool/ps3dar.py`）与 STING `PCK`/`SDAT`/`.mes.bin`（`tool/stingpck.py`、`tool/stingmes.py`）只读解析库预备，详格式见 [file-formats.md](file-formats.md)。

---

## 四、同厂引擎探针实测：《WHITE ALBUM》Steam 版 ✅

对《WHITE ALBUM: Memories like Falling Snow》（2023 年 Steam 版，同为 AQUAPLUS PS3 全年龄 Motion Portrait 版移植 PC）做了只读目录与文件头实测，记录如下作为首选候选参照：

### 1. 运行时与可执行文件
- 主程序 PE 架构：`Machine = 0x014C`（32 位 x86），标准 6 节（`.text`、`.rdata`、`.data`、`_RDATA`、`.rsrc`、`.reloc`），**无 `.bind` 节，未见 SteamStub 加壳**，可直接静态分析。
- 随附 DLL：`steam_api.dll` + FFmpeg 运行库（`avcodec-58.dll`、`avformat-58.dll`、`avutil-56.dll`、`swscale-5.dll` 等），视频解码已彻底脱离旧版 Windows DirectShow。
- 品牌纹理实证：`Data/logo_STING.tex`（移植开发商 STING）、`Data/logo_SSMP.tex`（Motion Portrait 相关标识）。

### 2. 目录分层（资源与语言清晰解耦）
- **跨语言共享区**：
  - `Data/`：`BGM.pck`、`PatternFade.pck`、`SPVoice.pck`、`SystemSE.pck`、`Debug.fnt`
  - `Data/Game/`：`BG.pck`、`Voice.pck`、`SE.pck`、`LipSync.pck`、`AMP.pck`、`EventList.bin`、`PanelList.bin`
  - `Data/Game/MP/`：`AnimeTable.bin`、`C.pck`、`M.pck`、`V.pck`（Motion Portrait 动态立绘数据）
  - `Data/Movie/`：`*.movie`（无字幕通用影片）
- **语言隔离区（`Data/Game/ENG/`）**：
  - `Script.sdat`（剧本与文本容器）
  - `Font.pck`（语言字库）
  - 全部界面纹理（`TitleParts.tex`、`OptionParts.tex`、`SaveLoad.tex`、`AlbumModeParts.pck` 等）
  - `Movie/`：带字幕影片（OP/ED/歌曲/缩略图）

### 3. 文件头魔数实测

| 后缀 / 文件 | 前导魔数（ASCII） | 说明 |
|---|---|---|
| `*.pck` 与 `Script.sdat` | `Filename            `（20 字节，尾随空格） | 同一套 STING/AQUAPLUS 打包容器格式；`Script.sdat` 并非裸脚本，而是同类归档（前部为 chunk 大小与定长文件名偏移表）。 |
| `*.tex` | `Texture         `（16 字节） | 专属纹理容器。 |
| `Debug.fnt` | `Table           `（16 字节） | 字体映射表。 |
| `*.movie` | `....ftypisom`（标准 MP4） | 标准 MPEG-4 容器，经内置 FFmpeg 播放。 |

> 对 WA2VE 的启示：若 WA2VE 沿用此架构，四语目录（如 `JPN`/`ENG`/`CHS`/`CHT`）大概率各自承载 `Script.sdat`、`Font.pck` 与语言 UI，而音频/背景/MP 共享；还原补丁的脚本与多语言适配面会高度聚焦。

---

## 五、已知格式与社区工具线索 ✅

### PC 原版（权威素材提取）
- **归档格式**：
  - `KCAP`（魔数 `0x5041434B`，`bak/char/fnt/grp/script.pak`）：16 字节头 + 44 字节/条索引（`GARbro` `Leaf/ArcPAK.cs` 确认索引中 8 字节元信息为 `uint32 crc` + `uint32 unpacked_size`），压缩段走标准 4 KB 滑动窗口 LZSS（初值 `0x20`，写指针 `0xFEE`）。
  - `LAC0`（魔数 `0x0043414C`，`BGM/SE/VOICE.PAK`）：8 字节头 + 40 字节/条索引，`GARbro` `Leaf/ArcLAC.cs` 确认 32 字节文件名域为**逐字节 `XOR 0xFF` 的 CP932**，末字节（偏移 `0x1F`）为 `IsPacked` 标志，内含 OGG/WAV。
  - `mv*.pak`：视频文件，可直接由 `ffmpeg` 读取。
- **社区参考工具**：`famadeuser/WhiteAlbum2_Unpaker`、`TodokanaiTL/WA2EnglishPatch`、`xhyf2666/WhiteAlbum2SpecialCHS`。

### PS3 / PSV 版与现代 AQUAPLUS 工具线索
- PS3 汉化工具链：`kid23/WHITE_ALBUM2`（含解包、脚本处理、文本回灌、Eboot 字库扩容）。
- PSV 移植参考：`wetor/PSV_WHITE_ALBUM2`（基于 `kid23` 逻辑）。
- 现代 AQUAPLUS `.sdat`/`.pck` 工具线索：`marcussacana/AquaPlusEditor`。

---

## 六、预研素材版本清单

| 编号 | 版本 / 角色 | 必需度 | 用途 | 环境变量 |
|---|---|---|---|---|
| 1 | PC 原版（完整整合版或 2018 Extended Edition，纯净日文） | **必需** | 18+ 权威信源：本体原版日文脚本、H 场景 CG、立绘、语音。若为 EE 则同步覆盖未来 MAS 扩展需求。 | `WA2_ORIG_DIR` |
| 2 | PS3 版《WHITE ALBUM2 幸せの向こう側》（或 PSV 版，优先 PS3） | **必需** | 发售前全年龄本体基线，用于提前完成 PC ↔ PS3 全量脚本对齐与语义判读。 | `WA2_PS3_DIR` |
| 3 | 《WHITE ALBUM: Memories like Falling Snow》Steam 版 | **已就位** | 同厂 PS3→Steam 引擎探针，用于提前验证 `.pck`/`.sdat`/`.tex`/`MP/` 解析工具链。 | `WA1_STEAM_DIR` |
| 4 | PC 原版社区中文汉化语料（独立于纯净日文版存放） | **强烈推荐（可选）** | WA2VE 官方简中不包含被删 H 场景译文；备齐高质量社区中文语料（并核实授权与署名要求），可在发售后为还原区间提供高质量简中覆盖。 | `WA2_CN_CORPUS_DIR` |
| 5 | WA2VE Steam 版（2027-03-25 发售） | 发售后必需 | 最终只读基线（放 `backup/`）与实机验收目标。 | `WA2VE_STEAM_DIR` |
