# IIC1 · 高位深整数图像无损压缩器

面向**显式通道数与样本位宽**的整数图像（1–64 bit/样本，1–64 通道）的无损
压缩工具。自行实现了邻域预测、有符号残差映射和可解码的熵编码路径，码流
（`.iic` / magic `IIC1`）记录尺寸、行组织、预测模式、熵模式与块组织，
解码器仅凭码流字段即可恢复真实样本，并以 CRC32 做端到端校验。

**纯 Python 标准库实现，无第三方依赖、无需联网。** 已在 Python 3.11 /
Linux 上通过全部 51 项自动化测试（`tests/test_codec.py` 28 项 +
`tests/test_acceptance.py` 23 项独立验收测试），并配有独立验收套件、
受控变异演练与可重建的失败种子 bundle（见下文“独立验收层”）。

---

## 图形入口（压缩对照窗口 / 检查页）

```bash
# 在仓库根目录执行（三种等价入口，二选一即可）
python run_gui.py
python -m intimg.cli gui
python -m intimg.gui --host 127.0.0.1 --port 8765
```

启动后用浏览器打开（默认会尝试自动打开）：

```
http://127.0.0.1:8765/
```

页面提供两个页签：

- 打开页面后会**自动加载内置示例**（交错通道 64×48×3 · 16bit，确定性种子
  20261202）并走一遍真实的“后端编码 → 解码核对 → 分块读取”流程，直接呈现
  检查页；空状态中的“一键加载内置示例”按钮可随时重试或重新生成。
1. **压缩对照**（整数压缩用的压缩对照窗口）
   - 载入本地原始整数文件（填写 W/H/C/B、行组织、样本打包方式），或由后端
     生成验证图案：线性斜坡、孤立极值、最小-最大相邻、交错通道、确定性随机；
   - 选择预测模式（无 / 左邻 / 上邻 / Paeth / 均值）、熵路径
     （Golomb-Rice / 固定位宽基线）与独立块行数；
   - 点击“编码并逐样本对照”：后端执行真实编码→解码，结果区呈现
     **原图、重建图、逐样本差值**三张画布（支持通道选择与 RGB 合成、
     鼠标悬停查看逐样本数值），并给出不一致样本数、最大绝对差、CRC 状态、
     总文件大小与**各段开销表/堆叠条**、块明细；
   - 可下载 `.iic`、导出逐样本差 CSV、一键执行
     **多种输入分块读取同一码流**的一致性测试；
   - 任何规格/长度/截断/解码异常都通过界面红色异常区提示（后端返回 400/500
     JSON 错误）；
   - 载入方式第三项 **“验收回归样例”**：下拉选择独立验收层的手工 golden /
     位宽边界样例（行尾极值↔下行首回绕、全黑 1bit 哈希碰撞、三通道 16bit
     交错、B8/B12/B16 边界大样本），点击“从压缩对照窗口打开该回归样例”后
     自动填入推荐预测/熵/块行数；此后手动改选预测模式再编码，
     **“独立验收层”卡片会用与主实现结构不同的参照解码器重新核对**：
     逐阶段轨迹表（P/规则/残差 d/映射 u/还原样本/位末偏移）、
     原图重建与逐样本差异常坐标、内容 CRC、规则计数；编码完成后自动运行，
     也可手动重跑或点击“运行验收套件”查看 21 项快速检查 / 变异 / 资源上限 /
     开销指标汇总。
2. **码流检查页**：打开任意 `.iic`，展示码流自描述字段、分段开销、
   CRC 校验、重建图与分块读取测试。

> 命令行只是辅助手段；图形界面是本工具的主要交互入口。图形界面中样本以
> JavaScript 数字传递，因此位宽输入限制为 1–32 bit（整数精确）；
> 命令行与测试完整支持到 64 bit。

---

## 命令行（辅助）

所有命令在仓库根目录、用 `python -m intimg.cli …` 运行。

### 编码原始整数图

原始文件默认按“每样本 `ceil(B/8)` 字节、小端无符号”解析（8/16/32/64 位
原生 raw 以及 10/12 位装入 2 字节容器都适用）：

```bash
python -m intimg.cli encode frame.raw frame.iic \
  --width 1920 --height 1080 --channels 3 --bits 16 \
  --layout pixel --packing le \
  --predictor paeth --entropy gr --block-rows 8
```

- `--layout pixel`：像素交错 `RGBRGB…`（默认）；`plane`：通道平面。
- `--packing bits`：输入为 B 位紧凑 MSB 打包流（长度须恰为
  `ceil(W*H*C*B/8)` 字节）。
- `--predictor`：`none | left | top | paeth | avg`（默认 `paeth`）。
- `--entropy`：`gr`（自实现块参数 Golomb-Rice，默认）或 `raw`
  （固定 B+1 位映射残差，对照基线）。
- `--block-rows`：每个独立可解码块的行数（默认 8）；最后一块为不足尾部。
- 输入文件长度与声明规格不符、样本超出位宽时，在编码前直接报错。

### 解码与校验

```bash
python -m intimg.cli decode frame.iic frame.rec.raw
```

解码会先做完整结构/CRC 校验，再重建并比对内容 CRC；输出默认是小端定宽
raw（与编码输入约定一致），可用 `--packing bits` 输出紧凑位打包。

### 查看码流字段与分段开销

```bash
python -m intimg.cli info frame.iic
```

输出尺寸、通道、位宽、行组织、预测/熵模式、块组织、CRC 状态，以及
magic/HDR/块元数据/种子/熵流/块分帧/TRL 各段字节数和每块明细。

### 生成内置验证图案

```bash
python -m intimg.cli pattern ramp ramp.iic -W 64 -H 48 -C 3 -B 16
python -m intimg.cli pattern adjacent adj.iic -W 16 -H 8 -C 2 -B 12
python -m intimg.cli pattern interleaved il.iic -W 40 -H 24 -C 4 -B 16 --seed 7
python -m intimg.cli pattern random rnd.iic -W 128 -H 96 -C 3 -B 16 --seed 42
```

图案名：`ramp` / `extrema` / `adjacent` / `interleaved` / `random`。

### 运行验证套件

```bash
python -m intimg.cli selftest          # 发现并运行 tests/ 下全部用例
# 或直接：
python3 -m unittest discover -s tests -v          # 51 项（含独立验收测试）
python3 -m unittest tests.test_acceptance -v     # 仅独立验收层 23 项
```

---

## 独立验收层（与主实现不同结构的简明参照）

`acceptance/` 是**独立于 `intimg/` 主实现的验收/取证层**，目标是避免
“同一套预测/映射函数编码后再解码、共享错误”。三条互不等价的路径互相核对：

1. `acceptance/catalog.py`：**可人工推导的 golden 阶段字面量**
   （每个符号的左/上/左上邻居、预测规则、P、残差 d、映射 u、还原值）；
2. `acceptance/reference.py`：只用标准库的**简明参照解码器**——自带 CRC32
   表、逐位游标、单游标容器行走（逐 chunk 校验 CRC）、按通道扫描线历史、
   逐符号 `Stage` 轨迹、从块索引开始的 `recover()`（正向/反向）；
3. `acceptance/forge.py`：独立的 `BitListPacker` 码流锻造器，按 golden
   字面量直接拼装合法/受控码流；生产 `intimg` 仅作为被交叉验证的 SUT，
   并用于生成大样本（B16 55,296 样本、B64 等）的主编码流。

### 一键套件与报告

```bash
python3 -m acceptance.run                 # 完整套件（25 检查 / 168 矩阵组合）
python3 -m acceptance.run --quick         # 快速套件（21 检查 / 20 矩阵组合）
python3 -m acceptance.run --out <dir>     # 自定义报告目录
```

产物（默认 `reports/acceptance/`）：

- `acceptance-report.json` / `acceptance-report.md`：全部检查、golden
  逐阶段比对、受控变异检出与**失败发生的字节/位偏移**、资源上限探测、
  合法数据的格式开销与压缩率（单独成表，未通过验证的图片不进入成功样本）、
  宽矩阵与失败种子索引；
- `bundles/bundle-index.json` 与 `bundles/<seed_id>/`：每个失败/回归种子
  一个可复算 bundle，含 `seed.json`（schema `iic-acceptance-seed/1`）、
  `original.json`、`original.raw`（规范小端序列化）、`legal.iic`、
  `target.iic`、`result.json`（解码/恢复/期望核对结果）。

### 关键取证场景（均有自动化断言）

- **行尾极值 ↔ 下一行首回绕**（4×3×1 B8 手工图 `[0,10,128,255 |
  0,200,1,0 | 255,0,64,64]`）：合法逐行重启流由独立锻造器生成，
  3 个 golden 块的全部阶段字面量逐一匹配；
- **缺失重启种子**：块 1 只有 11B 元数据（缺 1B 种子区），参照解码器在
  **文件字节 156 / 位偏移 1248 的 `seed` 阶段只拒绝块 1**；块 0/2
  前向与反向恢复的 `canonical_block_bytes` **位级相等**
  （`000a80ff`、`ff004040`），独立截取下一条带得到首列 `(0,2)=255`
  与全行 `[255,0,64,64]`；生产解码器同样拒绝；
- **损坏传播边界**：重封块 1 种子 0→1（并重算 BLK CRC）后，左预测使
  块 1 整行精确变为 `[1,201,2,1]`（恒定 +1 传播），块 0/块 2 不受影响；
  参照（内容 CRC 不符）与生产（ChecksumError）均拒绝；
- **全黑小样像素哈希碰撞**（2×2 B1）：Paeth 流与重封预测位 3→1 的流
  解码出字节相同的全零规范 raw 且内容 CRC 均合法；验收按 HDR 模式位与
  案例清单的**出处一致性**作出 `CONTINUE_PREDICTION` /
  `REJECT_REFERENCE (PROVENANCE_MODE_MISMATCH, bit 200)` 选择；
- **流式任意切断**：3 个极小流的**每一个字节前缀**（652 个切点）与
  大样本的确定性随机切点都被干净拒绝并给出位置，无原始异常逃逸；
- **位宽边界矩阵**：B ∈ {1,2,8,10,12,16,32,64}、C ∈ {1,2,3,4}、
  两种布局、五种预测、两种熵、多种块行数，主编码流同时被生产与参照
  逐点还原；
- **受控码流变异目录**：magic、HDR 预测位（不重封）、HDR 长度、
  BLK 块索引、熵区中部字节、TRL CRC 共 6 类标准变异，在每个手工案例上
  全部检出并记录偏移；另有重封语义变异（预测模式、GR↔固定映射切换、
  种子篡改）。

### 从单个种子重建原始图与压缩流

```bash
python3 -m acceptance.rebuild reports/acceptance/bundles/wrap-missing-restart
# 或传 seed.json 路径 / 任意 bundle 目录；--out 指定重建输出目录
```

重建器按 `seed.json` 中的 build 规格（`forge-explicit` / `main-encode` /
`mutation`）重新生成 `original.json`、`original.raw` 与各 `.iic`，
再跑严格解码、块索引前/反向恢复与期望核对；任一期望不符时退出码为 3。
`tests/test_acceptance.py` 中断言重建字节与套件当时检查的流**逐字节相同**。

### 资源上限

`acceptance/limited_worker.py` 在**导入解码器之前**安装
`RLIMIT_CPU`（软 5s / 硬 7s）与 `RLIMIT_AS`（默认 1024 MiB），
`acceptance/bounded.py` 再加墙钟超时；所有损坏探针在子进程内运行并
回传失败的阶段/字节/位偏移。自检证明 CPU 自旋被 SIGXCPU 终止、
96 MiB 地址上限使分配触顶（`limit_selftest` 两项均为真）。

### 源码变异演练（改代码 → 确认被识别 → 恢复）

```bash
python3 tools/mutation_drill.py          # 每个变异体跑 --quick 套件
python3 tools/mutation_drill.py --full   # 跑完整套件
```

演练对 `intimg/entropy.py`（zigzag 奇数反映射规则）与
`intimg/predictors.py`（左邻预测规则、Paeth 首选分支）施加单处、
锚点出现次数断言为 1 的文本变异，在全新子进程运行验收套件，要求
rc≠0 或 `summary.ok=false` 并记录失败检查 ID；随后在 `finally` 中按
备份字节恢复，并用 SHA-256 与 `git diff --quiet` 双重确认。
报告写入 `reports/acceptance/mutation-drill.json` / `.md`，
每次运行的完整套件报告与日志在
`reports/acceptance/mutation-drill-runs/<mutant-id>/`。
当前演练结果：3 个变异体全部被杀死（分别由
`golden/hand_wrap_restart`、`golden/hand_interleave_b16`、
`catalog/*` 与矩阵失败检出），源码哈希与演练前完全一致。

### GUI 交互的无浏览器验证

本环境没有 Playwright/Chromium 且无法联网安装浏览器，因此 GUI 验收使用
**jsdom 24 + 真实 HTTP 服务**（Node 注入 fetch/atob 与 2D canvas
桩）驱动 `tools/gui_smoke.js`：自动 demo 落定 → 选回归样例 → 打开 →
点编码 → 自动独立验收（12 阶段、12 样本一致、0 异常）→ 点“运行验收
套件”（21/21 PASS），全程零 jsdom 控制台错误；日志见
`reports/acceptance/gui-smoke.log`。这不等同于真实浏览器渲染验证。

---

## 空输入、行起点与尾部块

- **空输入**：`--width 0 --height 0`（仍需给 `--channels/--bits` 描述格式）
  配合 0 字节 raw，生成仅含 `HDR+TRL` 的 80 字节合法空流，解码得到 0 样本；
  非空字节配空规格会报长度错误。
- **行起点**：块首像素的每通道锚点样本以原始种子存入块头；块内新行首缺少
  左邻居时按预测模式回退到上邻居/种子（见 `docs/FORMAT.md` §4）。
- **尾部不足块**：`H` 不能被 `block_rows` 整除时，最后一块 `row_count`
  为剩余行数，解码器校验块带连续覆盖全部行。

---

## 数值安全

预测、求和与差分全部使用 Python 任意精度整数。样本域为 `[0, 2^B-1]`，
残差域为 `[-(2^B-1), 2^B-1]`；最小样本 `0` 与最大样本 `2^B-1` 相邻时
差分 `±(2^B-1)`，在 B=1..64 下均不溢出。残差经双射 zigzag 映射为
`[0, 2^(B+1)-2]` 的非负整数后再熵编码。

---

## 验证内容（不依赖编码器自统计）

`tests/test_codec.py`（28 个用例）覆盖：

- 斜坡、孤立极值、最小/最大相邻、交错通道、确定性随机五类图案；
  B = 1/2/8/10/12/16/32/64，C = 1..4，两种布局、五种预测、两种熵路径、
  多种块行数（含 `block_rows=1` 与大于 H 的单块）——**逐点完全一致**；
- 2-bit 2×2 全部 256 种样本组合、3-bit 全部 64 个相邻有序对的穷举；
- 平面布局与像素交错的坐标级一致性、紧凑位打包 raw 往返；
- 空流、短尾块、非法规格；
- **同一压缩流以 1/2/3/5/7/8/13/64/256/4096 字节等多种固定分块及
  随机不规则分块读取，结果与整字节读取逐点相同**；
- 对合法流的**每个截断前缀**都拒绝；对**每个字节**翻转都被 chunk CRC 或
  内容 CRC 拒绝；伪造长度、坏 magic、尾随垃圾、错误 raw 长度均报错；
- CLI `encode/decode/info/pattern` 子进程往返与截断退出码；
- 内置 HTTP 服务的 `/api/pattern|encode|decode|chunkcheck`、验收回归
  端点 `/api/regression-cases|regression-load|acceptance-verify|
  acceptance-suite`、静态页面与 400 异常路径。

独立验收层自身的 23 项测试（golden 阶段逐字比对、特殊 artifact、
切点、矩阵、变异偏移、资源上限、种子重建字节复现、上述 HTTP 契约）
见 `tests/test_acceptance.py` 与上文“独立验收层”章节。

端到端校验由码流 TRL 中的原始规范字节 CRC32 完成：解码器重建后重算比对，
而不是只看编码器统计表。

---

## Python API

```python
from intimg import Image, EncodeOptions, encode_image, decode_bytes
from intimg.rawio import make_pattern, dump_raw_bytes

img = make_pattern("interleaved", 64, 48, 3, 16, seed=1)
data, report = encode_image(img, EncodeOptions(
    predictor=3,      # paeth
    entropy=0,        # golomb-rice
    block_rows=8,
))
result = decode_bytes(data)          # 结构 + CRC + 范围全部校验
assert result.image.samples == img.samples
print(report.total_bytes, report.segments)
dump_raw_bytes(result.image, "le")   # 或写文件
```

分块读取：

```python
from intimg.codec import decode_chunks
for chunk_size, decoded in decode_chunks(data, [1, 2, 7, 64]).items():
    assert decoded.image.samples == img.samples
```

---

## 目录结构

```
intimg/
  model.py      # Image 模型、布局/预测/熵常量与规格校验
  errors.py     # 异常层级（截断/格式/校验/长度…）
  bitio.py      # MSB 位读写器、严格字节源与分块馈送
  predictors.py # 五种邻域预测、边界规则、坐标遍历
  entropy.py    # zigzag 残差映射 + 块最优 Golomb-Rice
  codec.py      # IIC1 chunk 容器、编码/解码、分段报告、分块解码
  rawio.py      # 原始整数文件读写（LE 定宽 / B 位紧凑）与测试图案
  cli.py        # 命令行：encode/decode/info/pattern/selftest/gui
  gui.py        # 图形入口：python -m intimg.gui
  webapp.py     # 标准库 HTTP 服务与 JSON API（含验收回归端点）
  static/       # 压缩对照窗口 + 码流检查页（index.html / app.js / styles.css）
acceptance/     # 独立验收层：reference 参照解码 / forge 独立锻造 / catalog 手工
                # golden / fixtures / mutate 受控变异 / bounded 资源上限子进程 /
                # engine 套件编排 / rebuild 种子重建 / report 渲染 / service GUI 门面 /
                # runner+run 入口（python3 -m acceptance.run）
tools/
  mutation_drill.py # 生产源码变异演练（变异→套件杀死→恢复+哈希/git 校验）
  gui_smoke.js      # jsdom 驱动的压缩对照窗口 + 验收卡片冒烟（无真实浏览器）
tests/
  test_codec.py      # 28 项 unittest（正确性/健壮性/分块/CLI/HTTP）
  test_acceptance.py  # 23 项独立验收层测试
reports/acceptance/  # 验收报告 JSON/MD、mutation-drill 报告、bundles/ 失败种子
docs/
  FORMAT.md     # IIC1 二进制格式完整说明
run_gui.py      # 图形入口便捷启动脚本
README.md
```

## 格式说明

完整二进制布局、字段偏移、预测公式、映射、Golomb-Rice 码、错误检测时机与
分段记账见 **[`docs/FORMAT.md`](docs/FORMAT.md)**。
