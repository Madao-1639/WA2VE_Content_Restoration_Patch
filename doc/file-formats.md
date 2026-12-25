# 文件格式规范

本文档记录项目已通过真实样本验证的静态文件格式与字节布局，覆盖三套相关引擎/版本族：PC 原版 Leaf 引擎（素材权威信源）、PS3 版《WHITE ALBUM2 幸せの向こう側》主机引擎（全年龄剧本基线）与 STING/AQUAPLUS 现代 Steam 移植引擎（同厂先例探针）。WA2VE 发售后的目标格式将在标定后增补为独立章节；引擎运行时机制（脚本派发、演出状态机、存档与变量持久化）统一归档于 [engine-mechanics.md](engine-mechanics.md)。

状态图例：✅ 已实测确认 ／ ⚠️ 部分确认（来源上游代码，待自身样本全量复核）

---

## 一、PC 原版 Leaf 引擎（WA2 整合版 / EE / EE_SP）✅

只读解析库：`tool/leafpak.py`（纯 Python 标准库）。

### 1. `KCAP` 归档（`script.pak` / `bak.pak` / `char.pak` / `grp.pak` / `fnt.pak`）

Little-Endian 布局：

- **文件头（16 字节）**：`0x00` 魔数 `"KCAP"`（u32 `0x5041434B`）；`0x04..0x0B` 两个 u32 元数据；`0x0C` 条目数 `count`（u32）。
- **索引区（`count × 44` 字节）**：每条 44 字节：
  - `+0x00` `u32 is_packed`（0 = 未压缩，1 = LZSS 压缩）
  - `+0x04` `char[24] name`（NUL 终止，CP932）
  - `+0x1C` `u32 crc`（由 `GARbro` `Leaf/ArcPAK.cs` 确认为 `EntryDefV2` 校验值）
  - `+0x20` `u32 unpacked_size`
  - `+0x24` `u32 offset`
  - `+0x28` `u32 size`
- **压缩数据区（`is_packed == 1`）**：前 8 字节为 `u32 packed_len` + `u32 unpacked_len`，随后 `size - 8` 字节为 4 KiB 滑动窗口 LZSS 流（缓冲初值 `0x20`，写指针初值 `0xFEE`；flag 位从低到高，1 = 1B 原文，0 = 2B 回引，12-bit 读指针 + 4-bit 长度 `+ 3`）。
  - **兼容实测差异**：官方 Leaf 打包器把 `packed_len` 写成含 8B 头的总长（`== size`），部分汉化重打包工具（如 `ck-gal.pak`）写成纯载荷长（`== size - 8`）；原版 exe 不校验 `packed_len`，直接传入 `size - 8`。解析器需同时接受两者。

### 2. `LAC0` 归档（`BGM.PAK` / `SE.PAK` / `VOICE.PAK`）

Little-Endian 布局：

- **文件头（8 字节）**：`0x00` 魔数 `"LAC\x00"`（u32 `0x0043414C`）；`0x04` 条目数 `count`（u32）。
- **索引区（`count × 40` 字节）**：每条 40 字节：
  - `+0x00` `byte[32] name_field`：前 31 字节遇到 `0x00` 前逐字节 `XOR 0xFF` 后按 CP932 解码为文件名；第 32 字节（偏移 `0x1F`）非零表示 `is_packed`。
  - `+0x20` `u32 size`
  - `+0x24` `u32 offset`
- **语音实测（WA2 EE）**：`VOICE.PAK` 含 38,736 条 `.ogg`、`IC/VOICE.PAK` 含 7,271 条 `.ogg`（均未压缩，直接为 `OggS`），命名形如 `<场景号>_<序号>_<角色ID>.OGG`（如 `1002_0000_10.OGG`）。
- **安装盘 `.LAC` 区分**：EE 实体安装盘自带的打包 `.LAC` 为 120 字节/条的明文 CP932 无压缩格式，与已安装游戏目录内的运行期 `LAC0`（`VOICE.PAK`/`BGM.PAK`/`SE.PAK`）不同；`extract_pc_timeline.py` 面向已安装（或已合并 DISC1 + DISC2）的运行期目录（同目录含 `script.pak`、`VOICE.PAK`、`IC/VOICE.PAK`）。

### 3. 脚本组织与 `LSCR` 字节码（`script.pak` / `IC/script.pak` / `ck-gal.pak`）

只读解析库：`tool/lscr.py`（纯 Python 标准库，已对 EE 全部 187 对剧本验证 100% 线性平铺、0 越界、全跳转目标落于 token 边界）。

- EE `script.pak` 共 379 成员，已完整包含 IC + CC + Coda 全部 **187 对剧本（`.bnr` + `.txt`）**，另含 `GFLAG.dat`、`GlobalDebug.dat`、`Global.vrb`、`LFScriptFunc.fnc`、`LFScriptFuncEx.fnc`（`IC/script.pak` 的 65 个有效成员为其真子集）。
  - 编号分布：`1xxx`（IC）30 场、`2xxx`（CC）85 场、`3xxx`（Coda）57 场、`5xxx` 10 场、`9xxx` 1 场、命名脚本 4 场（`LF3`、`catch`、`catch2`、`catch3`）。
  - 代码与文本彻底分离：实测 `script.pak` 与 `ck-gal.pak` 的 187 个 `.bnr` **逐字节 100% 相同**；`ck-gal.pak` 的 `.txt` 为兼容原版日文 exe 的 CP932 渲染，使用自定义字库码位映射（并非标准 GBK）。
- **`*.txt` 字符串表**：CP932 编码，首尾均带 ASCII 逗号 `0x2C`，直接按字节 `0x2C` 切分即得到与 `.bnr` 中 `(3, X)` 索引严格一致的字段空间（含首尾空字段；CP932 尾字节恒 `>= 0x40`，无转义/引号）。全库 187 文件共 118,908 字段，118,534 处引用 0 越界。
- **`*.bnr`（`LSCR` 32 位栈式字节码）**：
  - 头部：`4B magic "LSCR"` + `u32 header_size (= 12 + 8 × label_count)` + `u32 label_count` + `label_count × (u32 label_id, u32 byte_offset)` + `8B padding`；代码流起于 `code_offset = header_size + 8`，全为 `u32` 对齐词法项。
  - 词法项（`tag = words[pos]`）：`0` 控制流（`sub` 决定定长 2–6 words，特例 `sub=7` 为 `switch`，长 `4 + 2 × n` words；全部非零目标为文件内绝对字节偏移）；`1` 全局变量引用（2 words）；`2` 局部数组引用（2 words）；`3` 文本表索引（2 words）；`4` 引擎函数调用（2 words，操作数为函数 id）；`5` 立即数入栈（3 words：`subtype=3` i32 / `subtype=4` f32）；`6` RPN 运算符（2 words，`op=30` 为语句结束符）。
  - 关键语义映射（实测 71,243 行槽）：`SLoad`/`SCall`（op `0`/`1`）为跨脚本跳转；`SetMessageE`（op `131`）为常规对白（70,793）；`SetMessage`/`SetMessage2`（op `130`/`133`）为段内暂停/系统文本（380）；`SetSelectMess`（op `208`）为选项条目（70 条 / 34 组）；`VI`（op `137`）设置语音场景号、`VV`/`VX`（op `138`/`139`）拼装 `SSSS_LLLL_CC.OGG`（全库 46,015 条语音指令命中归档 46,014 条，正篇 100% 命中，唯一未命中为测试脚本 `LF3` 合成参数）。
- **`LFScriptFunc*.fnc` 函数签名表**：`u32 base_id`（`LFScriptFunc.fnc` 为 `0`、19 条；`LFScriptFuncEx.fnc` 为 `128`、111 条；合计 130 条）+ 若干定长 120 字节记录（`name[32], u32 flags, u32 return_type, u8 arg_types[16], i32 defaults[16]`）+ `argc` 字节 `,` 分隔符；`flags & 0xFF` 为参数数，`flags & 0x100` 为阻塞标记。
- **`GFLAG.dat` 与 `Global.vrb`**：`GFLAG.dat` 为 `u32 count` + `count × (u32 index, char[256] cp932_name)`（62 条）；`Global.vrb` 为 CRLF 文本 CSV `type,name,init`（29 条全局变量）。
- **动态 CG 变体表达式的静态求解**：`V`/`V2`/`H`/`H2` 的第 3 参数可为局部数组表达式（`3904.bnr` 中为 `(0+L0[0])`、`(2+L0[0])`、`(4+L0[0])`、`(6+L0[0])`）。`SetSelectMess`（op `208`）连续注册条目数即选项数，`SetSelect`（op `209`）返回当前选项下标（0 起）；`3904` 中 `L0[0] = SetSelect(0)+1` 经选项分支后 `L0[0] -= 1`，故全部 5 处调用点的 `L0[0]` 精确可达值集合为 `{0, 1}`（对应 `v210300/301`、`v210400..407`）。`script/scope/build_restore_asset_manifest.py` 对 `.bnr` 做语句级 CFG 前向抽象解释，自动求解该有限取值域并解析为精确 `grp` 成员，不写死映射。

### 4. 立绘归档与指令参数映射（`char.pak`）

只读勘察脚本：`script/scan/build_pc_portrait_state_map.py`（入库表 `resource/pc_portrait_state_map.json`，离线验收闸 `script/checks/check_pc_portrait_state_map.py`）。

- **`char.pak`**（KCAP 格式）：`char.pak` 含 1,293 条（1,292 个 `.tga` + 1 个非 TGA 条目 `buf`），`IC/char.pak` 含 405 条（401 个 `.tga`）；主归档 30 个 3 字母角色前缀分组（`set` 322、`kaz` 278、`koh` 152、`izu` 126、`mar` 79 等）。全部 TGA 命名严格服从 `^[a-z]{3}\d{6}\.tga$`（3 位角色前缀 + 6 位数字）。
- **立绘指令与 `pose_id` 映射**：`C`（op `154`，8 参数，12,224 次）、`CW`（op `155`，6 参数，2,095 次）、`CR`（op `156`，3 参数，559 次）、`CRW`（op `157`，1 参数，187 次），合计 15,065 次 sprite 事件。`C`/`CW` 第 2 参数 `pose_id` 等于 `<prefix3>\d{6}.tga` 中 6 位数字的整数值（如 `1101` → `kaz001101.tga`，`13101` → `kaz013101.tga`）；全库 14,319 次 `pose_id` 引用中 13,167 次（91.95%）命中 `char.pak` 的 920 个 `pose_id` 键，219 个唯一 `pose_id`（1,152 次）未命中，196 个键存在多角色前缀碰撞。
- **未解析口径**：碰撞与未命中项不得猜测补全，统一标 `pending_s0_calibration`，待发售后 `S0` 引擎标定结合角色槽位、脚本上下文与实机演出收敛。

---

## 二、PS3 版《WHITE ALBUM2 幸せの向こう側》（`BLJM60571`）✅ / ⚠️

只读解析库：`tool/ps3dar.py`（纯 Python 标准库，内置标准 `lzma` 分块解压）。

### 1. 目录构成与存储分工

- `PS3_GAME/USRDIR/EBOOT.BIN`：PS3 SELF/NPDRM 加密可执行文件（魔数 `"SCE\x00"`，`key_revision 0x001c`、`self_type APP`）。解密后的 `EBOOT.ELF` 为 64 位大端 PowerPC ELF；**全部剧本脚本（`.bnr` / `.txt`，ELZMA 压缩）内嵌于其资源表**（基址差 `EBOOT_OFFSET = 0x10000`，每条 16 字节 Big-Endian：`name_off, data_off, uncomp_size, block_size`；实测日文原版 v1.00 起点为 `0x106EDC`，v1.01 起点为 `0x10765C`，两者恰好相差 `120 × 16 = 0x780` 字节）。实测该表共 437 条（216 `.bnr` + 216 `.txt` + 2 `.fnc` + 2 `.dat` + 1 `.vrb`），`tool/ps3eboot.py` 命中偏移或 `1001_bnr` 锚点后均会向前按 16 字节步长倒推回真正第 0 项，避免多版本偏移落入表中部而漏掉前部成员；全部成员 ELZMA 解压长度与 `uncomp_size` 逐一相等。
- `PS3_GAME/USRDIR/data.dar`（1.91 GB，2,929 成员：1,663 压缩 + 1,266 未压缩）：图形、纹理、音效与特效资源（实测类型：`.at3` RIFF、`.gtf` 魔数 `0xFF010102`、`.eg` 魔数 `0x67452301`、`.inas` 魔数 `INAS`、`.pkgdds`）。不含剧本脚本。
- `PS3_GAME/USRDIR/voice.dar`（2.41 GB，45,087 成员，全未压缩）：全部为 `RIFF` ATRAC3（`.at3`）语音数据。
- `PS3_GAME/USRDIR/movie/mv*.pam`：视频文件（`mv00`–`mv25` + `thumb_a/b`）。

### 2. `DAR` 归档与分块 `ELZMA` 格式 ✅

- **文件头（16 字节，Little-Endian）**：`u32 magic = 0x00000DAC`、`u32 part = 0x00010000`、`u32 count`、`u32 reserved = 0`。
- **索引区（`count × 32` 字节，Little-Endian）**：每条 32 字节：`u32 size`（解压后大小）、`u32 zsize`（压缩大小，0 表示未压缩）、`u64 offset`、16 字节保留零。
- **分块 `ELZMA`（`zsize > 0`）**：按 64 KiB（`0x10000`）分块压缩，每块 16 字节头 + 原始 LZMA1 流 + 16 字节对齐填充：
  - `+0x00` `u32 block_uncomp_size`
  - `+0x04` `u32 block_comp_size`
  - `+0x08` `byte[5] lzma_props`（`lc/lp/pb` + `u32 dict_size`）+ 3 字节填充
  - `+0x10` `byte[block_comp_size]` 原始 LZMA1 压缩流，步进 `((block_comp_size + 0x1F) // 0x10) * 0x10`。
  - 实测：`data.dar` 抽样 199 条全部无损解压，解压长度与索引 `size` **199 / 199 逐字节一致**。
  - 解码字典窗口须至少取 `max(header_dict_size, block_uncomp_size, 4096)`：WA2 ELZMA 头内常声明 `0x4000`，但编码流可能引用至整个 64 KiB 块内距离；仅按声明窗口解码会报 `Corrupt input data`。

### 3. PS3 剧本与文本（`.bnr` / `.txt`）实测

- PS3 `.bnr` 与 PC 同为 **Little-Endian `LSCR`** 字节码格式，指令集沿用同一套 `LSCR` 标签与 `LFScriptFunc*.fnc` 函数编号；PS3 `LFScriptFunc.fnc` 19 条、`LFScriptFuncEx.fnc` 116 条（新增 `VXV`/`Wait2`/`IfSkip`/`GetSkip2`/`VWait`/`EyeCatch`/`InfoAdditionalContent`/`Trophy`/`GetTrialFlag` 等 235–243 号函数）。216 / 216 个 PS3 `.bnr` 可 100% 线性平铺解析，文本索引 0 越界；日文原版 v1.00 `.txt` 为标准 CP932 日文原文（平假名占比 `0.563`，CP932 解码 0 错误）。
- **自定义 2 字节字库码文本（PC `ck-gal.pak` 与 PS3 汉化补丁）**：两者均沿用 `byte >= 0x81` 取 2 字节 `(b1 << 8) | b2`、`< 0x81` 取单字节 ASCII 的词法切分（`tool/glyphmap.py`）。实测 `ck-gal.pak` 与 `script.pak` 全部 187 个剧本的 `.txt` 字段数 100% 一致；PS3 汉化版 `EBOOT.ELF` 在 `0x120D00` 处存有 3,863 项递增合法码位表，全库 3,618 个 2 字节码全部落在该表内。

---

## 三、STING / AQUAPLUS 现代移植引擎（探针：《WHITE ALBUM》Steam 版）✅

只读解析库：`tool/stingpck.py`（纯 Python 标准库，自动兼容三代段头宽度与大小端）；脚本流解析：`tool/stingmes.py`（纯 Python 标准库，仅覆盖已实证的文本行记录、控制码与指令段切分）。

### 1. `Filename` + `Pack` 容器（`*.pck` 与 `Script.sdat`）

容器由 `Filename` 段 + 对齐填充 + `Pack` 段 + 数据区组成，每个段由「固定宽度 ASCII 段名（右侧空格填充）+ `u32` 段总长」引导。实测与上游工具（`AquaPlusEditor`）确认存在三代段名宽度演进：

| 代际 | 样本 | 段名宽度 | 字节序 | 对齐 |
|---|---|---:|---|---|
| 旧代 / 主机移植 | WA1 2012 PS3→PC | 8 B（`"Filename"` / `"Pack    "`） | Big-Endian | 4 B / `0x100` |
| 中代 Steam | Utawarerumono Steam | 12 B（`"Filename    "` / `"Pack        "`） | Little-Endian | 8 B |
| 新代 Steam | WA1 2023 Steam | **20 B**（`"Filename            "` / `"Pack                "`） | Little-Endian | 8 B |

- **`Filename` 段载荷**：前 `count × 4` 字节为 `u32` 相对偏移表（`count = first_off / 4`），随后为 NUL 终止的 UTF-8 文件名串。
- **`Pack` 段载荷**：`u32 count` + `count × (u32 file_offset, u32 file_size)`（`file_offset` 为文件内绝对偏移）。

### 2. 探针实测内容（《WHITE ALBUM: Memories like Falling Snow》Steam 版）

- **跨语言共享区**：`Data/Game/BG.pck`（290 `.tex`）、`Voice.pck`（13,769 `.voice`）、`MP/C.pck`（101 个嵌套 `.pck`，Motion Portrait）。
- **语言隔离区（`Data/Game/ENG/`）**：
  - `Script.sdat`（20B 头 PCK，1,107 成员 = 1,106 个 `P*.mes.bin` + 1 个 `.flag`）：内部 `.mes.bin` 为紧凑二进制指令流 + 明文 UTF-8/ASCII 对白字符串（无加密），详见下节。
  - `Font.pck`（3 个 `.fnt`）、全部界面 `*.tex`（16B 魔数 `"Texture         "`）、带字幕 `*.movie`（标准 MP4 `ftypisom`，FFmpeg 解码）。

### 3. `P*.mes.bin` 文本行记录与指令段切分

只读解析库：`tool/stingmes.py`（与 `tool/stingpck.py` 成套，纯 Python 标准库，支持 `--sdat <Script.sdat>` 与 `--mes <单文件>` 输出字节布局摘要）。

- **已实证的文本行记录（8 字节头 + 双 NUL 终止文本）**：`0x0f + u16 msg_id (LE，可跳号) + byte[5] header_flags + UTF-8 文本 + 0x0000`。`header_flags[0]` 恒 `0x00`；文本记录之外的字节归入非文本指令段（位于相邻文本行之间及文件首尾）。`msg_id` 是脚本内消息编号而非行序号。
- **未证实字段口径**：`header_flags` 内部的 `param` / `attr` 字段划分与语义、以及非文本指令段的 opcode 操作数均标「待 `S0` 标定」，不猜测、不下语义定案。
- **繁中 `CHN/Script.sdat` 与英文 `ENG/Script.sdat` 跨语言对拍实证**：
  - **结构与指令段跨语言恒等**：两语成员数（1,107 = 1,106 `.mes.bin` + 1 `Script.flag` 8,192 B）、有文本文件数（1,066）、高频 `header_flags`（`00 00 00 00 00` 4,255、`00 00 01 00 00` 2,765、`00 00 02 00 00` 2,475）及非文本指令段前 2 字节（`41 00` 41,535、`11 01` 1,089）**逐项精确相等**；`ENG` 全量 1,106 文件经 `tool/stingmes.py` 逐字节无损往返重建 0 空洞 0 重叠。
  - **文本长度与偏移表重定基特征**：`.mes.bin` 文件头前 20 B 为纯指令流（跨不同长度文件逐字节一致），不含文件级文本记录偏移表；跨语言总字节数差异（`CHN` 3,327,565 B / 46,935 行 / `\k` 5,356 / `\n` 3,970 vs `ENG` 3,406,602 B / 46,948 行 / `\k` 5,366 / `\n` 14,360）由外层 `Script.sdat` 的 `Pack` 偏移表承接重定基。
  - **待 `S0` 标定的单 NUL 选项条目**：在 `ENG/Script.sdat` 非文本指令段内另观测到 176 处 `0x0f + u16 msg_id + flags + "h\x00\x00"`（100% 紧跟 `42 01`）与 381 处 `0x0f + u16 msg_id + 00 00 ff ff ff + 文本 + 0x00`（单 NUL 终止选项文本）；当前 `tool/stingmes.py` 将其保留在非文本指令段内维持无损往返，留待 `S0` 标定。
- **范围边界**：WA1 属同厂探针而非目标游戏，全量勘察大表不入库 `resource/`，仅在此保留字节布局与跨语言对拍实证。
