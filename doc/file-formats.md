# 文件格式规范

本文档记录项目已通过真实样本验证的静态文件格式与字节布局，覆盖三套相关引擎/版本族：PC 原版 Leaf 引擎（素材权威信源）、PS3 版《WHITE ALBUM2 幸せの向こう側》主机引擎（全年龄剧本基线）与 STING/AQUAPLUS 现代 Steam 移植引擎（同厂先例探针）。WA2VE 发售后的目标格式将在标定后增补为独立章节。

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

### 3. 脚本组织（`script.pak` / `IC/script.pak` / `ck-gal.pak`）

- EE `script.pak` 共 379 成员，已完整包含 IC + CC + Coda 全部 **187 对剧本（`.bnr` + `.txt`）**，另含 `GFLAG.dat`、`GlobalDebug.dat`、`Global.vrb`、`LFScriptFunc.fnc`、`LFScriptFuncEx.fnc`（`IC/script.pak` 的 65 个有效成员为其真子集）。
  - 编号分布：`1xxx`（IC）30 场、`2xxx`（CC）85 场、`3xxx`（Coda）57 场、`5xxx` 10 场、`9xxx` 1 场、命名脚本 4 场（`LF3`、`catch`、`catch2`、`catch3`）。
- **代码与文本彻底分离**：
  - `*.bnr`：魔数 `"LSCR"`，保存脚本字节码指令流与对文本表项的索引。实测 `script.pak` 与 `ck-gal.pak` 的 187 个 `.bnr` **逐字节 100% 相同**。
  - `*.txt`：CP932 编码，以英文逗号 `,` 分隔的字符串表（包含资源名如 `mv01`、`sepia.AMP`、角色名、带 `\n` 与 `<R汉字|注音>` 的对白）。
  - **CK-GAL 汉化文本编码注意**：`ck-gal.pak` 的 `.txt` 为兼容原版日文 exe 的 CP932 渲染，使用自定义字库码位映射（并非标准 GBK），提取其简体中文语料时须配合对应码表还原。

---

## 二、PS3 版《WHITE ALBUM2 幸せの向こう側》（`BLJM60571`）✅ / ⚠️

只读解析库：`tool/ps3dar.py`（纯 Python 标准库，内置标准 `lzma` 分块解压）。

### 1. 目录构成与存储分工

- `PS3_GAME/USRDIR/EBOOT.BIN`（7.10 MB）：PS3 SELF/NPDRM 加密可执行文件（魔数 `"SCE\x00"`）。**全部剧本脚本（`.bnr` / `.txt`，ELZMA 压缩）内嵌于解密后的 `EBOOT.ELF`**（参考上游 `kid23/WHITE_ALBUM2`：`WA2_EBOOT101_INDEX = 0x10765C`，基址差 `EBOOT_OFFSET = 0x10000`，每条 16 字节 Big-Endian：`name_off, data_off, uncomp_size, block_size`）。⚠️ 解密 `EBOOT.BIN → EBOOT.ELF` 后可全量导出并实测验证。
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

---

## 三、STING / AQUAPLUS 现代移植引擎（探针：《WHITE ALBUM》Steam 版）✅

只读解析库：`tool/stingpck.py`（纯 Python 标准库，自动兼容三代段头宽度与大小端）。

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
  - `Script.sdat`（20B 头 PCK，1,107 成员 = 1,106 个 `P*.mes.bin` + 1 个 `.flag`）：内部 `.mes.bin` 为紧凑二进制指令流 + 明文 UTF-8/ASCII 对白字符串（无加密）。
  - `Font.pck`（3 个 `.fnt`）、全部界面 `*.tex`（16B 魔数 `"Texture         "`）、带字幕 `*.movie`（标准 MP4 `ftypisom`，FFmpeg 解码）。
