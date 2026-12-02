# IIC1 独立验收报告

- 报告 schema：`iic-acceptance-report/1`
- 生成时间（UTC）：2026-12-02T20:23:23Z
- 验收层版本：`1.0.0-acceptance`；运行模式：**quick**
- 环境：Python 3.11.2 / Linux-7.0.14-linuxkit-aarch64-with-glibc2.36
- 耗时：2.57s
- 总体结论：**存在失败（见末尾 Failure 列表）**

## 1. 总览

| 指标 | 值 |
| --- | --- |
| 检查项总数 | 21 |
| 通过 | 15 |
| 失败 | 6 |
| 矩阵组合 | 5/20 通过（失败 15） |
| 资源上限自检 | 通过 |
| 已验证成功样例（白名单） | hand_black_collision |
| 可重建种子数 | 6 |

> 只有完整通过三路径核对（手工 golden 阶段 / 独立参照 / 生产解码器）的样例
> 才进入 `verified_sample_ids` 与第 6 节开销指标；未验证图片不混入成功样本。

## 2. 检查明细

| check_id | 检查 | 结果 | 关键证据 |
| --- | --- | --- | --- |
| golden/hand_wrap_restart | 手工 golden 逐阶段核对：行尾极值↔下行首像素回绕 · 合法逐行重启（手工 golden） | ❌ | 阶段不符 0/12 |
| golden/hand_black_collision | 手工 golden 逐阶段核对：全黑 2×2·1bit · 像素哈希相等的引用决策（手工 golden） | ✅ | 阶段不符 0/4 |
| golden/hand_interleave_b16 | 手工 golden 逐阶段核对：三通道交错 3×2·16bit · 极值差分与固定位宽（手工 golden） | ❌ | 阶段不符 0/18 |
| catalog/extreme_pairs_b8 | 目录样例三路径核对：2×2·8bit 最小/最大棋盘相邻 | ❌ | 地标 OK |
| catalog/big_boundary_b16 | 目录样例三路径核对：大样本 192×96×3·16bit 位宽边界与行回绕 | ❌ | 地标 OK |
| catalog/interleave_chan4_b12 | 目录样例三路径核对：48×32×4·12bit 四通道交错 | ❌ | 地标 OK |
| catalog/big_boundary_b64 | 目录样例三路径核对：大样本 48×16·64bit 全位宽边界（仅验收/CLI） | ❌ | 地标 OK |
| special/A-legal-restart | 行尾极值↔下行首回绕：合法逐行重启码流可被双解码器接受 | ✅ |  |
| special/A-missing-restart-isolation | 缺失重启种子：只拒绝块 1，余块前/反向恢复位级相等，下一条带首列正确 | ✅ | 正反位级一致=True |
| special/A-bad-seed-propagation-boundary | 重封坏种子：+1 误差在块内按左预测逐样本传播，下一条带首列与全行不受影响 | ✅ |  |
| special/B-black-collision-decision | 全黑小样像素哈希相等：按模式出处证据选择 继续预测 / 拒绝引用 | ✅ |  |
| special/C-entropy-rule-switch | 受控变异：GR↔固定位宽映射规则切换并重封，独立参照必须识别不一致 | ✅ |  |
| cuts/every-prefix/hand_wrap_restart | 任意前缀切断（0..399 每一字节）均被干净拒绝：hand_wrap_restart | ✅ | 切断异常 0 |
| cuts/every-prefix/hand_black_collision | 任意前缀切断（0..105 每一字节）均被干净拒绝：hand_black_collision | ✅ | 切断异常 0 |
| cuts/every-prefix/hand_interleave_b16 | 任意前缀切断（0..148 每一字节）均被干净拒绝：hand_interleave_b16 | ✅ | 切断异常 0 |
| cuts/random/big_boundary_b16 | 大样本确定性随机切断 12 处：全部干净拒绝并给出位置 | ✅ | 切断异常 0 |
| cuts/random/interleave_chan4_b12 | 大样本确定性随机切断 12 处：全部干净拒绝并给出位置 | ✅ | 切断异常 0 |
| cuts/random/big_boundary_b64 | 大样本确定性随机切断 12 处：全部干净拒绝并给出位置 | ✅ | 切断异常 0 |
| mutations/catalog/hand_wrap_restart | 受控变异目录 6 项（偏移定位+CRC/语义）：hand_wrap_restart | ✅ | 变异检出 6/6 |
| mutations/catalog/hand_black_collision | 受控变异目录 6 项（偏移定位+CRC/语义）：hand_black_collision | ✅ | 变异检出 6/6 |
| mutations/catalog/hand_interleave_b16 | 受控变异目录 6 项（偏移定位+CRC/语义）：hand_interleave_b16 | ✅ | 变异检出 6/6 |

## 3. 手工 golden 逐阶段核对（防共享错误锚点）

三张可人工推导的小图（行尾极值回绕 / 全黑 1bit 哈希碰撞 / 三通道 16bit 交错）
的预测值 P、规则、残差 d、映射 u、还原值均由裸算术工作表转录为 `catalog.py`
字面量，再由结构独立的 `forge.py` 打包成真实 IIC1；`reference.py` 以逐符号游标
重新解出同一批阶段。任一预测/映射规则被改动都会在此处产生字段不符。

### golden/hand_wrap_restart ❌

| 项 | 值 |
| --- | --- |
| 阶段数（golden/observed） | 12 / 12 |
| 阶段字面量不符数 | 0 |
| 参照还原==原图 | ✅ |
| 参照内容 CRC | ✅ |
| 生产解码器交叉 | `{"error_type": "ChecksumError", "message": "content CRC mismatch: stream says 5a3e918c, recomputed c9b4dba2; decoded samples are corrupt"}` |
| 流字节数 | 399 |

### golden/hand_black_collision ✅

| 项 | 值 |
| --- | --- |
| 阶段数（golden/observed） | 4 / 4 |
| 阶段字面量不符数 | 0 |
| 参照还原==原图 | ✅ |
| 参照内容 CRC | ✅ |
| 生产解码器交叉 | `{"decoded_samples": 4, "crc_verified": true, "matches_original": true}` |
| 流字节数 | 105 |

### golden/hand_interleave_b16 ❌

| 项 | 值 |
| --- | --- |
| 阶段数（golden/observed） | 18 / 18 |
| 阶段字面量不符数 | 0 |
| 参照还原==原图 | ✅ |
| 参照内容 CRC | ✅ |
| 生产解码器交叉 | `{"error_type": "VerificationError", "message": "block #0 sample (1,1,c=1) reconstructed as 65536 outside [0, 65535] (residual/prediction arithmetic or corrupted stream)"}` |
| 流字节数 | 148 |

## 4. 受控码流变异与失败偏移

所有变异记录精确字节/位偏移；原始篡改不重封 CRC（应在 chunk CRC/容器阶段拒绝），
语义变异重封受影响 chunk CRC（容器自洽，考验解码/出处/内容核对）。

### mutations/catalog/hand_wrap_restart ✅ （6/6 检出）

| 变异 | 说明 | CRC | 字节偏移 | 位偏移 | 失败阶段 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| flip-magic | 翻转魔数首字节（无重封） | 不重封 | 0 | 0 | magic | 检出 |
| flip-hdr-predictor-raw | 翻转 HDR 预测模式位但不重封 CRC | 不重封 | 25 | 200 | chunk-crc | 检出 |
| flip-hdr-length | 伪造 HDR chunk 声明长度低字节（32→255，容器 walks 越界/错位） | 不重封 | 8 | 64 | chunk-crc | 检出 |
| flip-blk-index | 翻转首个 BLK 块索引字节（无重封） | 不重封 | 56 | 448 | chunk-crc | 检出 |
| flip-entropy-byte | 翻转熵区中部字节（无重封） | 不重封 | 100 | 800 | chunk-crc | 检出 |
| flip-trl-crc | 翻转 TRL CRC 首字节（无重封） | 不重封 | 395 | 3160 | chunk-crc | 检出 |

### mutations/catalog/hand_black_collision ✅ （6/6 检出）

| 变异 | 说明 | CRC | 字节偏移 | 位偏移 | 失败阶段 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| flip-magic | 翻转魔数首字节（无重封） | 不重封 | 0 | 0 | magic | 检出 |
| flip-hdr-predictor-raw | 翻转 HDR 预测模式位但不重封 CRC | 不重封 | 25 | 200 | chunk-crc | 检出 |
| flip-hdr-length | 伪造 HDR chunk 声明长度低字节（32→255，容器 walks 越界/错位） | 不重封 | 8 | 64 | chunk-payload | 检出 |
| flip-blk-index | 翻转首个 BLK 块索引字节（无重封） | 不重封 | 56 | 448 | chunk-crc | 检出 |
| flip-entropy-byte | 翻转熵区中部字节（无重封） | 不重封 | 68 | 544 | chunk-crc | 检出 |
| flip-trl-crc | 翻转 TRL CRC 首字节（无重封） | 不重封 | 101 | 808 | chunk-crc | 检出 |

### mutations/catalog/hand_interleave_b16 ✅ （6/6 检出）

| 变异 | 说明 | CRC | 字节偏移 | 位偏移 | 失败阶段 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| flip-magic | 翻转魔数首字节（无重封） | 不重封 | 0 | 0 | magic | 检出 |
| flip-hdr-predictor-raw | 翻转 HDR 预测模式位但不重封 CRC | 不重封 | 25 | 200 | chunk-crc | 检出 |
| flip-hdr-length | 伪造 HDR chunk 声明长度低字节（32→255，容器 walks 越界/错位） | 不重封 | 8 | 64 | chunk-payload | 检出 |
| flip-blk-index | 翻转首个 BLK 块索引字节（无重封） | 不重封 | 56 | 448 | chunk-crc | 检出 |
| flip-entropy-byte | 翻转熵区中部字节（无重封） | 不重封 | 92 | 736 | chunk-crc | 检出 |
| flip-trl-crc | 翻转 TRL CRC 首字节（无重封） | 不重封 | 144 | 1152 | chunk-crc | 检出 |

## 5. 损坏输入的运行时间 / 内存上限探测

Worker 在导入解码器**之前**安装 `RLIMIT_CPU=5.0s`、`RLIMIT_AS=1024MB`，运行端另有 wall timeout=25.0s。

| 自检项 | 结果 |
| --- | --- |
| CPU 上限生效（死循环被 SIGXCPU 杀死，returncode=-24） | ✅ |
| 内存上限生效（分配触发 MemoryError/RLIMIT_AS） | ✅ |
| spin 探测 | `{"outcome": "worker-crash", "returncode": -24, "wall_s": 2.021}` |
| alloc 探测 | `{"outcome": "memory_limit", "allocated_mb": 80, "max_rss_kb": 91944}` |
| 所有损坏探测均在上限内终止 | ✅ |

| 探测 | 路径 | 结果 | 阶段 | 字节偏移 | 位偏移 | 耗时s | 峰值RSS KB | rc |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| missing-restart/ref | ref | rejected | seed | 156 | 1248 | 0.022 | 54528 | 0 |
| missing-restart/main | main | rejected |  |  |  | 0.023 | 54528 | 0 |
| bad-seed/ref-strict-crc | ref | rejected | content-crc | 375 | 3000 | 0.022 | 54528 | 0 |
| bad-seed/main | main | rejected |  |  |  | 0.022 | 54528 | 0 |
| black-mode-mut/ref | ref | decoded |  |  |  | 0.021 | 54528 | 0 |
| big16-prefix-cut/ref | ref | rejected | chunk-payload | 46572 |  | 0.023 | 54528 | 0 |

## 6. 合法数据格式开销与压缩率（单独记录，仅含已验证样例）

| 样例 | 来源 | 规格 | 模式 | 原始RAW B | IIC B | 开销B | IIC/RAW | RAW/IIC | 容器含开销 bps | 熵载荷 bps | 块数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| hand_black_collision | forge-golden | 2×2×1 B1 L0 | P3/golomb-rice/br2 | 4 | 105 | 101 | 26.25 | 0.038095 | 210.0 | 2.0 | 1 |

说明：极小手工样例的容器/种子/块元数据固定开销占比很高，不代表压缩效率；
大样本 `big_boundary_b16` 与 `interleave_chan4_b12` 的比率反映真实压缩表现。

## 7. 宽矩阵覆盖

共 20 个 tiny 组合：位宽 B∈{1,2,8,10,12,16,32,64}、通道 C∈{1,2,3,4}、两种布局、5 种预测器、两种熵路径、block_rows∈{1,3}；每个组合都要求 主编码→主解码→独立参照解码→逐样本一致→内容CRC。

矩阵失败：
- M1-quick L0 P1 E0: VerificationError block #0 sample (2,0,c=1) reconstructed as 4096 outside [0, 4095] (residual/prediction arithmetic or corrupted stream)
- M1-quick L0 P1 E1: VerificationError block #0 sample (2,0,c=1) reconstructed as 4096 outside [0, 4095] (residual/prediction arithmetic or corrupted stream)
- M1-quick L0 P3 E0: VerificationError block #0 sample (2,0,c=1) reconstructed as 4096 outside [0, 4095] (residual/prediction arithmetic or corrupted stream)
- M1-quick L0 P3 E1: VerificationError block #0 sample (2,0,c=1) reconstructed as 4096 outside [0, 4095] (residual/prediction arithmetic or corrupted stream)
- M1-quick L1 P1 E0: VerificationError block #0 sample (3,0,c=0) reconstructed as 4096 outside [0, 4095] (residual/prediction arithmetic or corrupted stream)
- M1-quick L1 P1 E1: VerificationError block #0 sample (3,0,c=0) reconstructed as 4096 outside [0, 4095] (residual/prediction arithmetic or corrupted stream)
- M1-quick L1 P3 E0: VerificationError block #0 sample (3,0,c=0) reconstructed as 4096 outside [0, 4095] (residual/prediction arithmetic or corrupted stream)
- M1-quick L1 P3 E1: VerificationError block #0 sample (3,0,c=0) reconstructed as 4096 outside [0, 4095] (residual/prediction arithmetic or corrupted stream)
- M2-quick B1 C3 GR: VerificationError block #0 sample (1,1,c=1) reconstructed as 2 outside [0, 1] (residual/prediction arithmetic or corrupted stream)
- M2-quick B8 C1 GR: ChecksumError content CRC mismatch: stream says a0ad295b, recomputed 0fcd28ca; decoded samples are corrupt
- M2-quick B8 C3 GR: ChecksumError content CRC mismatch: stream says 4d219d27, recomputed 18dbf23b; decoded samples are corrupt
- M2-quick B16 C1 GR: ChecksumError content CRC mismatch: stream says 3ec54a8a, recomputed e4e65307; decoded samples are corrupt
- M2-quick B16 C3 GR: ChecksumError content CRC mismatch: stream says b4b7bd1d, recomputed 4f7ba05d; decoded samples are corrupt
- M2-quick B64 C1 GR: ChecksumError content CRC mismatch: stream says 361cf62a, recomputed ec776c18; decoded samples are corrupt
- M2-quick B64 C3 GR: ChecksumError content CRC mismatch: stream says 37a4bbd3, recomputed 6ef705a2; decoded samples are corrupt

## 8. 失败种子与复现

每个种子是单个 `seed.json`（schema `iic-acceptance-seed/1`），内嵌原始图样本与
确定性码流构建描述；重建命令：

```bash
python3 -m acceptance.rebuild reports/acceptance/bundles/<seed_id> --out /tmp/rebuilt
python3 -m acceptance.run --out reports/acceptance   # 重新生成整份报告与 bundle
python3 -m unittest tests.test_acceptance -v            # 验收测试
python3 tools/mutation_drill.py                        # 主实现变异演练（自动恢复）
```

| 种子 ID | 标题 | Bundle 路径 | 期望要点 |
| --- | --- | --- | --- |
| golden-hand_wrap_restart | [重建种子] 行尾极值↔下行首像素回绕 · 合法逐行重启（手工 golden） | reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone/bundles/golden-hand_wrap_restart | outcome=all-stages-match |
| golden-hand_black_collision | [重建种子] 全黑 2×2·1bit · 像素哈希相等的引用决策（手工 golden） | reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone/bundles/golden-hand_black_collision | outcome=all-stages-match |
| golden-hand_interleave_b16 | [重建种子] 三通道交错 3×2·16bit · 极值差分与固定位宽（手工 golden） | reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone/bundles/golden-hand_interleave_b16 | outcome=all-stages-match |
| wrap-missing-restart | 失败种子：回绕图缺失块1历史种子 | reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone/bundles/wrap-missing-restart | outcome=block-isolated, rejected_block=1, stage=seed, byte_offset=156, bit_offset=1248 |
| wrap-bad-seed-propagation | 失败种子：块1种子 0→1（重封CRC）传播边界 | reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone/bundles/wrap-bad-seed-propagation | outcome=grid-diverge-then-content-crc |
| black-mode-collision | 失败种子：全黑流预测模式 3→1 重封（哈希碰撞决策） | reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone/bundles/black-mode-collision | outcome=provenance-reject, bit_offset=200 |

## 9. 失败明细（复算入口）

### ❌ golden/hand_wrap_restart — 手工 golden 逐阶段核对：行尾极值↔下行首像素回绕 · 合法逐行重启（手工 golden）

```json
{
  "case_id": "hand_wrap_restart",
  "stage_count_expected": 12,
  "stage_count_observed": 12,
  "stage_mismatches": 0,
  "first_mismatches": [],
  "ref_samples_match_original": true,
  "ref_content_crc_ok": true,
  "ref_failure": null,
  "main_crossdecode": {
    "error_type": "ChecksumError",
    "message": "content CRC mismatch: stream says 5a3e918c, recomputed c9b4dba2; decoded samples are corrupt"
  },
  "stream_bytes": 399
}
```

### ❌ golden/hand_interleave_b16 — 手工 golden 逐阶段核对：三通道交错 3×2·16bit · 极值差分与固定位宽（手工 golden）

```json
{
  "case_id": "hand_interleave_b16",
  "stage_count_expected": 18,
  "stage_count_observed": 18,
  "stage_mismatches": 0,
  "first_mismatches": [],
  "ref_samples_match_original": true,
  "ref_content_crc_ok": true,
  "ref_failure": null,
  "main_crossdecode": {
    "error_type": "VerificationError",
    "message": "block #0 sample (1,1,c=1) reconstructed as 65536 outside [0, 65535] (residual/prediction arithmetic or corrupted stream)"
  },
  "stream_bytes": 148
}
```

### ❌ catalog/extreme_pairs_b8 — 目录样例三路径核对：2×2·8bit 最小/最大棋盘相邻

```json
{
  "case_id": "extreme_pairs_b8",
  "origin": "main-encode",
  "samples": 4,
  "stage_count": 4,
  "ref_matches_original": true,
  "ref_content_crc_ok": true,
  "ref_failure": null,
  "landmarks": [],
  "landmarks_ok": true,
  "main_crossdecode": {
    "error_type": "ChecksumError",
    "message": "content CRC mismatch: stream says 0cf81683, recomputed 7bff2615; decoded samples are corrupt"
  },
  "pixel_fingerprint": {
    "sha256_canonical_raw": "10db5223d19bd1d58c2b8eb3c723b0ba104cf17564f9434e53e1b9e642fb3b37",
    "sha256_samples_joined": "08587ed0f012cee5fe34ef8b989a68d4d14d3a8be03a6dd1c8c402ec5908aaef",
    "additive_sum": 510,
    "raw_bytes": 4
  },
  "stream_bytes": 134,
  "tags": [
    "extreme-diff",
    "bit-width-boundary"
  ]
}
```

### ❌ catalog/big_boundary_b16 — 目录样例三路径核对：大样本 192×96×3·16bit 位宽边界与行回绕

```json
{
  "case_id": "big_boundary_b16",
  "origin": "main-encode",
  "samples": 55296,
  "stage_count": 55296,
  "ref_matches_original": true,
  "ref_content_crc_ok": true,
  "ref_failure": null,
  "landmarks": [
    {
      "coord": [
        0,
        0,
        2
      ],
      "expected": 0,
      "observed": 0,
      "ok": true
    },
    {
      "coord": [
        191,
        95,
        2
      ],
      "expected": 65535,
      "observed": 65535,
      "ok": true
    },
    {
      "coord": [
        10,
        10,
        0
      ],
      "expected": 0,
      "observed": 0,
      "ok": true
    },
    {
      "coord": [
        11,
        10,
        0
      ],
      "expected": 65535,
      "observed": 65535,
      "ok": true
    },
    {
      "coord": [
        10,
        11,
        0
      ],
      "expected": 65535,
      "observed": 65535,
      "ok": true
    },
    {
      "coord": [
        10,
        12,
        0
      ],
      "expected": 0,
      "observed": 0,
      "ok": true
    },
    {
      "coord": [
        0,
        47,
        1
      ],
      "expected": 0,
      "observed": 0,
      "ok": true
    },
    {
      "coord": [
        191,
        47,
        1
      ],
      "expected": 65535,
      "observed": 65535,
      "ok": true
    }
  ],
  "landmarks_ok": true,
  "main_crossdecode": {
    "error_type": "VerificationError",
    "message": "block #1 sample (189,9,c=2) reconstructed as 65589 outside [0, 65535] (residual/prediction arithmetic or corrupted stream)"
  },
  "pixel_fingerprint": {
    "sha256_canonical_raw": "ad247369ce4138f904ed4819cd186eb28596b1d0d8ad0f57bf90b29361e46d34",
    "sha256_samples_joined": "cf2bfb037975ffed569c88f0957ef657f475b5821ef53ab83d7969b4c55608cc",
    "additive_sum": 1802401775,
    "raw_bytes": 110592
  },
  "stream_bytes": 111710,
  "tags": [
    "large",
    "bit-width-boundary",
    "wraparound",
    "strip-boundary"
  ]
}
```

### ❌ catalog/interleave_chan4_b12 — 目录样例三路径核对：48×32×4·12bit 四通道交错

```json
{
  "case_id": "interleave_chan4_b12",
  "origin": "main-encode",
  "samples": 6144,
  "stage_count": 6144,
  "ref_matches_original": true,
  "ref_content_crc_ok": true,
  "ref_failure": null,
  "landmarks": [],
  "landmarks_ok": true,
  "main_crossdecode": {
    "error_type": "ChecksumError",
    "message": "content CRC mismatch: stream says 6b8e768f, recomputed 9f96042b; decoded samples are corrupt"
  },
  "pixel_fingerprint": {
    "sha256_canonical_raw": "52a18b88a57ca8317f02ed8dd79f69e12b5deb9568b0feea1e3321bd8901d031",
    "sha256_samples_joined": "401a62d0383accf24999b16ea532ebc5822b1a10d556810c832796e026d41574",
    "additive_sum": 11005532,
    "raw_bytes": 12288
  },
  "stream_bytes": 9432,
  "tags": [
    "large",
    "channel-interleave",
    "bit-width-boundary"
  ]
}
```

### ❌ catalog/big_boundary_b64 — 目录样例三路径核对：大样本 48×16·64bit 全位宽边界（仅验收/CLI）

```json
{
  "case_id": "big_boundary_b64",
  "origin": "main-encode",
  "samples": 768,
  "stage_count": 768,
  "ref_matches_original": true,
  "ref_content_crc_ok": true,
  "ref_failure": null,
  "landmarks": [],
  "landmarks_ok": true,
  "main_crossdecode": {
    "error_type": "VerificationError",
    "message": "block #3 sample (47,15,c=0) reconstructed as 18446744073709551639 outside [0, 18446744073709551615] (residual/prediction arithmetic or corrupted stream)"
  },
  "pixel_fingerprint": {
    "sha256_canonical_raw": "9bce0e3cbe07c881941936025711a9bce80c51b7df56c0aad698f4356f6905d0",
    "sha256_samples_joined": "c5c7e80086ff0283033af88452ec3bb3f7f0a3bd9289d5e2c95982ea34245c62",
    "additive_sum": 3754671079881745646,
    "raw_bytes": 6144
  },
  "stream_bytes": 6436,
  "tags": [
    "large",
    "bit-width-boundary",
    "b64"
  ]
}
```

