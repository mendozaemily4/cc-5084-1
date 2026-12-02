# 代码变异演练报告（mutation drill）

- 报告 schema：`iic-mutation-drill/1`
- 生成时间：2026-12-02T20:23:18+00:00
- Python：3.11.2 · linux
- 套件模式：`quick`（快速）
- 基线（未变异树）：rc=0，summary.ok=True
- 变异体数量：3；全部被杀死：**True**；代码全部恢复并校验：**True**

## 演练方法

对生产源码做单处、出现次数断言为 1 的文本变异，随后在全新子进程运行 `python3 -m acceptance.run`；验收套件包含三条互不等价的核对路径（手工 golden 字面量、独立标准库参照解码器、生产解码器交叉验证）与168/20 组矩阵。变异体被杀死的判据：套件进程退出码非 0 或 `acceptance-report.json` 的 `summary.ok=false`。每个变异体在 `finally` 中按备份字节原样恢复，并以 SHA-256 与 `git diff --quiet` 双重确认。

## 变异体结果

| 变异体 | 规则族 | 目标文件 | 套件 rc | 耗时 s | 杀死 | 命中的预期失败族 | 恢复校验 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `code-zigzag-odd-offbyone` | residual-mapping | `intimg/entropy.py` | 1 | 2.67 | ✅ | golden/hand_wrap_restart=是, catalog/=是, matrix=否 | sha256+git 一致 |
| `code-left-predictor-plus-one` | predictor-rule | `intimg/predictors.py` | 1 | 2.95 | ✅ | golden/hand_wrap_restart=是, catalog/=是, matrix=否 | sha256+git 一致 |
| `code-paeth-first-choice-to-tl` | predictor-rule | `intimg/predictors.py` | 1 | 2.54 | ✅ | matrix=否, catalog/=是 | sha256+git 一致 |

### code-zigzag-odd-offbyone — 残差映射规则变异：zigzag 奇数反映射少减 1

unmap_residual 奇数分支由 -((u>>1)+1) 改为 -(u>>1)，所有负残差还原值产生 -1 偏差；独立参照解码器使用自有映射，必须在 golden/catalog/matrix 中识别不一致。

- 锚点替换：`if u & 1:
        return -((u >> 1) + 1)` → `if u & 1:
        return -(u >> 1)`
- 变异前 SHA-256：`f46b2166c02738b17b9da41dc6a299b10dc5acef4a066c8bf5459650d4ffebc6`
- 变异后 SHA-256：`203b970533b50d6bc49460bba955f40f8b68350514e4f662cf35b57cadfeea17`
- 恢复后 SHA-256：`f46b2166c02738b17b9da41dc6a299b10dc5acef4a066c8bf5459650d4ffebc6`
- 运行目录：`reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone`（含 `acceptance-report.json` 与 `drill-run.log`）
- 套件汇总：检查 15/21 通过；矩阵 5/20；ok=False
- 失败检查 ID：
  - `golden/hand_wrap_restart`
  - `golden/hand_interleave_b16`
  - `catalog/extreme_pairs_b8`
  - `catalog/big_boundary_b16`
  - `catalog/interleave_chan4_b12`
  - `catalog/big_boundary_b64`

<details><summary>套件日志尾部</summary>

```text
========================================================================
IIC1 acceptance suite (quick) -> /workspace/reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone
checks 15/21 passed; matrix 5/20; bounded=True; ok=False; elapsed=2.57s
report: /workspace/reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone/acceptance-report.md
bundles: 6 seeds under /workspace/reports/acceptance/mutation-drill-runs/code-zigzag-odd-offbyone/bundles
  - golden-hand_wrap_restart     target=decoded expect_matches={'decoded_and_matches': True}
  - golden-hand_black_collision  target=decoded expect_matches={'decoded_and_matches': True}
  - golden-hand_interleave_b16   target=decoded expect_matches={'decoded_and_matches': True}
  - wrap-missing-restart         target=rejected expect_matches={'rejected_block': True, 'reject_stage': True, 'byte_offset': True, 'bit_offset': True, 'surviving_blocks': True, 'reverse_bit_equal': True, 'row_bytes_0': True, 'row_bytes_2': True}
  - wrap-bad-seed-propagation    target=rejected expect_matches={'content_crc_rejected_or_mismatch': True}
  - black-mode-collision         target=decoded expect_matches={'black_pixels_still_decode': True}

FAILURES:
  ✗ golden/hand_wrap_restart: 手工 golden 逐阶段核对：行尾极值↔下行首像素回绕 · 合法逐行重启（手工 golden）
  ✗ golden/hand_interleave_b16: 手工 golden 逐阶段核对：三通道交错 3×2·16bit · 极值差分与固定位宽（手工 golden）
  ✗ catalog/extreme_pairs_b8: 目录样例三路径核对：2×2·8bit 最小/最大棋盘相邻
  ✗ catalog/big_boundary_b16: 目录样例三路径核对：大样本 192×96×3·16bit 位宽边界与行回绕
  ✗ catalog/interleave_chan4_b12: 目录样例三路径核对：48×32×4·12bit 四通道交错
  ✗ catalog/big_boundary_b64: 目录样例三路径核对：大样本 48×16·64bit 全位宽边界（仅验收/CLI）
========================================================================

```

</details>

### code-left-predictor-plus-one — 预测规则变异：左邻预测返回值被 +1

predict_at 的 PRED_LEFT 分支在有左邻时返回 left+1；手工 golden 回绕流的逐阶段字面量由独立参照核对，生产解码器对独立锻造码流的交叉解码必然失配。

- 锚点替换：`if mode == PRED_LEFT:
        if left is not None:
            return left` → `if mode == PRED_LEFT:
        if left is not None:
            return left + 1`
- 变异前 SHA-256：`4f6389103a8192647314360ff4591ab58d89ca37a20b3b65f0b150de2b12b654`
- 变异后 SHA-256：`caae73043b002d2e78a07cc7093553912e712e11d08c8fe41eb954905834b526`
- 恢复后 SHA-256：`4f6389103a8192647314360ff4591ab58d89ca37a20b3b65f0b150de2b12b654`
- 运行目录：`reports/acceptance/mutation-drill-runs/code-left-predictor-plus-one`（含 `acceptance-report.json` 与 `drill-run.log`）
- 套件汇总：检查 18/21 通过；矩阵 14/20；ok=False
- 失败检查 ID：
  - `golden/hand_wrap_restart`
  - `golden/hand_interleave_b16`
  - `catalog/big_boundary_b64`

<details><summary>套件日志尾部</summary>

```text
========================================================================
IIC1 acceptance suite (quick) -> /workspace/reports/acceptance/mutation-drill-runs/code-left-predictor-plus-one
checks 18/21 passed; matrix 14/20; bounded=True; ok=False; elapsed=2.84s
report: /workspace/reports/acceptance/mutation-drill-runs/code-left-predictor-plus-one/acceptance-report.md
bundles: 6 seeds under /workspace/reports/acceptance/mutation-drill-runs/code-left-predictor-plus-one/bundles
  - golden-hand_wrap_restart     target=decoded expect_matches={'decoded_and_matches': True}
  - golden-hand_black_collision  target=decoded expect_matches={'decoded_and_matches': True}
  - golden-hand_interleave_b16   target=decoded expect_matches={'decoded_and_matches': True}
  - wrap-missing-restart         target=rejected expect_matches={'rejected_block': True, 'reject_stage': True, 'byte_offset': True, 'bit_offset': True, 'surviving_blocks': True, 'reverse_bit_equal': True, 'row_bytes_0': True, 'row_bytes_2': True}
  - wrap-bad-seed-propagation    target=rejected expect_matches={'content_crc_rejected_or_mismatch': True}
  - black-mode-collision         target=decoded expect_matches={'black_pixels_still_decode': True}

FAILURES:
  ✗ golden/hand_wrap_restart: 手工 golden 逐阶段核对：行尾极值↔下行首像素回绕 · 合法逐行重启（手工 golden）
  ✗ golden/hand_interleave_b16: 手工 golden 逐阶段核对：三通道交错 3×2·16bit · 极值差分与固定位宽（手工 golden）
  ✗ catalog/big_boundary_b64: 目录样例三路径核对：大样本 48×16·64bit 全位宽边界（仅验收/CLI）
========================================================================

```

</details>

### code-paeth-first-choice-to-tl — 预测规则变异：Paeth 首选左邻 a 时改取左上角 c

paeth() 第一判定分支（pa<=pb 且 pa<=pc，正确选择 a）被改为返回 c；主编码矩阵中 Paeth 样例由生产路径编码/解码自洽，但结构不同的独立参照按正确 Paeth 规则重解码，必须出现重建分歧。

- 锚点替换：`if pa <= pb and pa <= pc:
        return a` → `if pa <= pb and pa <= pc:
        return c`
- 变异前 SHA-256：`4f6389103a8192647314360ff4591ab58d89ca37a20b3b65f0b150de2b12b654`
- 变异后 SHA-256：`124f6f2ba2e0ac8b82d46085fcee337340a929a71078572964d367608ada7607`
- 恢复后 SHA-256：`4f6389103a8192647314360ff4591ab58d89ca37a20b3b65f0b150de2b12b654`
- 运行目录：`reports/acceptance/mutation-drill-runs/code-paeth-first-choice-to-tl`（含 `acceptance-report.json` 与 `drill-run.log`）
- 套件汇总：检查 19/21 通过；矩阵 14/20；ok=False
- 失败检查 ID：
  - `catalog/big_boundary_b16`
  - `catalog/interleave_chan4_b12`

<details><summary>套件日志尾部</summary>

```text
========================================================================
IIC1 acceptance suite (quick) -> /workspace/reports/acceptance/mutation-drill-runs/code-paeth-first-choice-to-tl
checks 19/21 passed; matrix 14/20; bounded=True; ok=False; elapsed=2.45s
report: /workspace/reports/acceptance/mutation-drill-runs/code-paeth-first-choice-to-tl/acceptance-report.md
bundles: 6 seeds under /workspace/reports/acceptance/mutation-drill-runs/code-paeth-first-choice-to-tl/bundles
  - golden-hand_wrap_restart     target=decoded expect_matches={'decoded_and_matches': True}
  - golden-hand_black_collision  target=decoded expect_matches={'decoded_and_matches': True}
  - golden-hand_interleave_b16   target=decoded expect_matches={'decoded_and_matches': True}
  - wrap-missing-restart         target=rejected expect_matches={'rejected_block': True, 'reject_stage': True, 'byte_offset': True, 'bit_offset': True, 'surviving_blocks': True, 'reverse_bit_equal': True, 'row_bytes_0': True, 'row_bytes_2': True}
  - wrap-bad-seed-propagation    target=rejected expect_matches={'content_crc_rejected_or_mismatch': True}
  - black-mode-collision         target=decoded expect_matches={'black_pixels_still_decode': True}

FAILURES:
  ✗ catalog/big_boundary_b16: 目录样例三路径核对：大样本 192×96×3·16bit 位宽边界与行回绕
  ✗ catalog/interleave_chan4_b12: 目录样例三路径核对：48×32×4·12bit 四通道交错
========================================================================

```

</details>

## 结论

所有代码变异体均被独立验收层识别（套件失败并给出检查 ID），且目标源码已逐字节恢复、SHA-256 与 git 工作区校验一致。这证明验收测试不是让同一套预测/映射函数自编码自解码而共享错误。
