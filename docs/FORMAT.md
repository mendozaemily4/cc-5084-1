# IIC1 — 高位深整数图像无损压缩码流格式说明

版本：`IIC1` format version 1
实现：`intimg/`（纯 Python 标准库，编码器与解码器在同一仓库）

IIC1 是一个面向**显式通道数与样本位宽**的整数图像无损压缩容器。编码路径为：

```
整数样本
  → 按行带（row band）分块，块首保存 C 个种子样本
  → 邻域预测（none / left / top / Paeth / avg，任意精度整数运算）
  → 有符号残差的双射 zigzag 映射
  → 每块自选参数 k 的 Golomb-Rice 熵编码（或固定 B+1 位基线）
  → 带长度与 CRC32 保护的 chunk 容器
  → TRL 记录原始规范字节的 CRC32 与长度
```

解码器先完成**全部结构解析与 chunk CRC 校验**，之后才访问任何熵数据；
重建后再做样本范围检查与内容 CRC 比对。因此错误长度、截断、篡改都会在
“实际解码像素”之前被拒绝。

---

## 1. 顶层布局

所有多字节整数均为**小端序**。位字段（熵流、种子位打包）为 **MSB first**。

```
File        := Magic Chunk(HDR) Chunk(BLK)* Chunk(TRL)
Magic       := b"IIC1"                         # 4 字节
Chunk       := Tag(4) | Length(u32) | Payload(Length) | Crc32(u32)
Crc32       := CRC32( Tag || Length(u32) || Payload )   # zlib 多项式，低 32 位
```

- `Tag` 固定为 4 字节 ASCII：`HDR `、`BLK `、`TRL `（含尾随空格）。
- 每个 chunk 的总长度 = `8 + Length + 4`（tag+length 头 8 字节，CRC 4 字节）。
- 第一个 chunk 必须是 `HDR `；最后一个必须是 `TRL `；`HDR` 与 `TRL` 各恰好一个；
  `BLK` 数量等于行带数。未知 tag、重复/错位的 TRL 均为格式错误。
- chunk 声明长度超过实现上限（256 MiB）时，解析器在读取载荷前直接报错。

空图像定义为 `width = height = 0`，但 `channels` 与 `bits` 仍给出有效格式
（例如 `C=3, B=8`）。空流只有 `Magic + HDR + TRL`，`block_rows=0`，无 BLK。

---

## 2. HDR 载荷（固定 32 字节）

使用小端结构 `<BIIHBBBBHBBQ`（前 27 字节），后接 5 个 `0x00` 填充到 32：

| 偏移 | 类型 | 字段 | 含义 |
|---:|---|---|---|
| 0 | u8 | `version` | 必须为 1 |
| 1 | u32 | `width` (W) | 图像宽（像素列数），空图像为 0 |
| 5 | u32 | `height` (H) | 图像高（行数），空图像为 0 |
| 9 | u16 | `channels` (C) | 通道数 1..64 |
| 11 | u8 | `bits` (B) | 样本位宽 1..64；样本取值域 `[0, 2^B-1]` |
| 12 | u8 | `layout` | 行组织/样本排列：`0` = 像素交错，`1` = 通道平面 |
| 13 | u8 | `predictor` | 预测模式，见 §4 |
| 14 | u8 | `entropy` | 熵路径：`0` = Golomb-Rice，`1` = 固定 B+1 位 |
| 15 | u16 | `block_rows` | 每个独立块包含的行数；空图像为 0 |
| 17 | u8 | `flags` | 保留，必须为 0 |
| 18 | u8 | `reserved` | 保留，必须为 0 |
| 19 | u64 | `total_samples` | 必须等于 `W*H*C` |
| 27 | 5×u8 | padding | 全 0 |

`layout` 决定扁平样本数组的坐标索引（编码顺序）：

- 像素交错（`0`，默认）：`index(x,y,c) = (y*W + x)*C + c`，即
  `R0 G0 B0 R1 G1 B1 …`。
- 通道平面（`1`）：`index(x,y,c) = c*W*H + y*W + x`，即每通道一整面。

码流记录尺寸、行组织、预测模式与熵模式；解码器只依据这些字段与码流数据恢复
真实样本，码流中**不存在**“附带的原始像素主体”。

---

## 3. BLK 载荷（每个行带一个独立块）

行带按行号切分：`y0 = 0, block_rows, 2*block_rows, …`，最后一块
`row_count = min(block_rows, H - y0)`，因此尾部不足一块被自然处理。
每个 BLK 载荷：

```
BLK Payload := BlockMeta(11) || SeedBytes(seed_len) || EntropyBytes( remainder )

BlockMeta := block_index(u32) | y0(u32) | row_count(u16) | golomb_k(u8)
```

- `block_index` 必须从 0 连续；`y0` 必须等于累计行位置；
  所有块的 `y0 + row_count` 必须恰好覆盖 `[0, H)`。
- `golomb_k`：Golomb-Rice 参数（0..B+1）；固定位宽熵模式下写 0。
- `seed_len = ceil(C*B/8)`。`SeedBytes` 是 `C` 个锚点样本
  `(x=0, y=y0, c=0..C-1)` 按 B 位 MSB-first 打包的原始值。
  这些种子让每个块可以**独立解码**：块首预测状态与邻居上下文在块内重建，
  不依赖任何其他块。
- `EntropyBytes` 是该块全部 `symbols = row_count * W * C` 个残差映射值的
  熵码位流（字节对齐，末尾补零）。解码器知道符号数，因此不需要结束标记；
  解码后检查未使用位数必须在 `[0, 8)`，否则视为长度/附加字节错误。

块独立性与“跨行预测复位”的冲突的处理决策：

> 不在行边界完全丢弃上方信息，也不假设块外数据；而是把图像切成行带块，
> 每块在块首保存 **C 个种子样本**（块首像素的每通道最左样本）作为锚点，
> 预测在块内连续使用上一行；块内每个新行的行首若没有左邻居，则按 §4 的
> 边界回退规则使用上邻居或种子。这样块可独立解码，行起点语义明确，
> 且每个块只付出 `ceil(C*B/8)` 字节种子开销。

---

## 4. 邻域预测

对每个逻辑样本 `(x, y, c)`（按 §2 的 layout 顺序遍历），定义同通道邻居：

- `L` = `(x-1, y, c)`（左）
- `T` = `(x, y-1, c)`（上，且 `y > y0`）
- `TL` = `(x-1, y-1, c)`（左上）

在块锚点 `(x=0, y=y0)`（每个通道一个）上，预测器直接取块头种子 `seed[c]`，
因此锚点残差恒为 0。其余位置按模式计算：

| `predictor` | 名称 | 规则 |
|---:|---|---|
| 0 | none | `P = 0`（残差即样本本身；锚点仍用种子） |
| 1 | left | `P = L`；`L` 缺失时取 `T`；都缺失取 `seed[c]` |
| 2 | top | `P = T`；`T` 缺失时取 `L`；都缺失取 `seed[c]` |
| 3 | paeth | `L,T,TL` 齐全时用 PNG Paeth：`p=L+T-TL`，在 `L/T/TL` 中选距 `p` 最近者（平局按 `L → T → TL`）；边界回退同 left |
| 4 | avg | 对可用的 `L,T` 取 `floor((L+T)/2)`；只有一个取该值；都没有取种子 |

**数值范围**：样本与预测值都在 `[0, 2^B-1]`，故残差 `d = sample - P`
严格落在 `[-(2^B-1), 2^B-1]`。实现全程使用 Python 任意精度整数
（`int`），不使用固定宽度累加器；最小样本 `0` 与最大样本 `2^B-1`
相邻（水平或垂直）时差分 `±(2^B-1)` 不会溢出。测试覆盖 B=1..64
的显式极值相邻。

---

## 5. 残差映射

把有符号残差 `d` 双射映射为非负整数 `u`（任意精度 zigzag）：

```
u =  2*d      ,  d >= 0
u = -2*d - 1  ,  d < 0
```

逆映射：

```
d =  u >> 1          ,  u 为偶数
d = -((u >> 1) + 1) ,  u 为奇数
```

`u` 的范围是 `[0, 2*(2^B-1)]`，最多需要 `B+1` 位。固定位宽熵模式
（`entropy=1`）即对每个 `u` 写 `B+1` 个 MSB-first 位。

---

## 6. Golomb-Rice 熵编码（`entropy=0`）

对每个块，编码器在 `k = 0 .. B+1` 中选择使该块总码长最小的参数
（平局取较小 `k`），把 `k` 写入 BLK 元数据。对映射值 `u`：

```
q = u >> k
r = u & ((1 << k) - 1)      # k=0 时 r 为空
码位 = Unary(q) || Bits(r, k)
Unary(q) = q 个 '0' 后接 1 个 '1'
```

解码器无需码表：读 unary 得 `q`，读 `k` 位得 `r`，恢复 `u = (q<<k)|r`，
再经 §5 逆映射得 `d`，最后 `sample = P + d`。编解码双方的符号顺序与
坐标遍历顺序完全一致（见 `predictors.iter_block_coords`）。

位写入器把字段累加进整数缓冲并按字节吐出；`finish()` 对末字节补零。
报告中的 `entropy_bits` 只统计符号位，`entropy_bytes` 为实际字节数。

---

## 7. TRL 载荷（20 字节）

```
trl_crc32    u32   # 规范原始样本字节的 CRC32
raw_length   u64   # total_samples * ceil(B/8)
sample_count u64  # = W*H*C
```

“规范原始样本字节”定义为：按码流 `layout` 的编码顺序，每个样本以
`sb = ceil(B/8)` 字节**小端无符号**序列化后拼接（与 CLI `decode`
默认输出的 `.raw` 一致）。解码器重建后用同一规则重算 CRC32 并与
`trl_crc32` 比较；不一致即抛出 `ChecksumError`。这是独立于编码器
统计表的端到端校验。

---

## 8. 错误检测时机与错误类型

解码器入口 `decode_bytes(data)` / `decode_reader(reader)` 的阶段：

1. **Magic**：不足 4 字节或不匹配 → `FormatError` / `TruncatedStreamError`。
2. **Chunk 结构解析**：逐 chunk 读 8 字节头；声明长度超过剩余输入或
   超过上限 → `TruncatedStreamError` / `FormatError`；载荷或 CRC
   读不满 → `TruncatedStreamError`。
3. **Chunk CRC**：`CRC32(tag||len||payload)` 不符 → `ChecksumError`。
   以上全部发生在任何 BLK 熵数据被解码之前。
4. **语义校验**：版本、枚举字段、规格上限、`total_samples`、块索引/行带
   连续性、`row_count`、`k` 范围、块载荷长度、熵区填充位数。
5. **重建与范围检查**：每个重建样本必须在 `[0, 2^B-1]`，否则
   `VerificationError`。
6. **内容校验**：TRL 长度/计数与头一致，规范原始字节 CRC32 一致。

原始输入加载（CLI/界面解析）同样先核对文件长度与
`W*H*C*ceil(B/8)`（或紧凑打包位数）是否精确相等，并检查每个样本
不超过 `B` 位，错误长度在编码前以 `InputLengthError` 报告。

已验证：对一个合法流的**每个前缀**截断都会被拒绝；对**每个字节**
单比特翻转都会被 chunk CRC 或内容 CRC 拒绝；伪造 chunk 长度、
尾随垃圾、坏 magic、错误 raw 长度均有明确异常。

---

## 9. 分段开销统计

编码报告（CLI `info` 与网页结果区共用）把文件字节精确拆分为：

| key | 段 | 字节来源 |
|---|---|---|
| `magic` | 容器魔数 | 4 |
| `hdr` | HDR chunk | `8 + 32 + 4 = 44` |
| `blk_meta` | 块元数据 | `11 × 块数` |
| `seed` | 种子样本 | `ceil(C*B/8) × 块数` |
| `entropy` | 熵编码残差 | 各 BLK 熵字节之和 |
| `blk_framing` | 块分帧 | `12 × 块数`（tag+len+crc） |
| `trl` | 尾校验 | `8 + 20 + 4 = 32` |

各段之和在代码中断言等于码流总字节。另有
`raw_reference_bytes = W*H*C*ceil(B/8)`、压缩比、熵 bit/样本、
每块 `k/种子字节/熵字节/符号数` 等明细。

---

## 10. 参考实现入口

- 编解码核心：`intimg/codec.py`
- 位流：`intimg/bitio.py`
- 预测：`intimg/predictors.py`
- 映射与 Golomb-Rice：`intimg/entropy.py`
- 原始整数图与图案：`intimg/rawio.py`
- 命令行：`intimg/cli.py`
- 图形对照窗口后端：`intimg/webapp.py` + `intimg/static/`
- 逐点/截断/分块/HTTP 测试：`tests/test_codec.py`
