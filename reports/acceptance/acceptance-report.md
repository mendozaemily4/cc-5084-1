# IIC1 独立验收报告

- 报告 schema：`iic-acceptance-report/1`
- 生成时间（UTC）：2026-12-02T20:29:40Z
- 验收层版本：`1.0.0-acceptance`；运行模式：**full**
- 环境：Python 3.11.2 / Linux-7.0.14-linuxkit-aarch64-with-glibc2.36
- 耗时：3.09s
- 总体结论：**通过（ALL GREEN）**

## 1. 总览

| 指标 | 值 |
| --- | --- |
| 检查项总数 | 25 |
| 通过 | 25 |
| 失败 | 0 |
| 矩阵组合 | 168/168 通过（失败 0） |
| 资源上限自检 | 通过 |
| 已验证成功样例（白名单） | big_boundary_b16, big_boundary_b64, extreme_pairs_b8, hand_black_collision, hand_interleave_b16, hand_wrap_restart, interleave_chan4_b12 |
| 可重建种子数 | 6 |

> 只有完整通过三路径核对（手工 golden 阶段 / 独立参照 / 生产解码器）的样例
> 才进入 `verified_sample_ids` 与第 6 节开销指标；未验证图片不混入成功样本。

## 2. 检查明细

| check_id | 检查 | 结果 | 关键证据 |
| --- | --- | --- | --- |
| golden/hand_wrap_restart | 手工 golden 逐阶段核对：行尾极值↔下行首像素回绕 · 合法逐行重启（手工 golden） | ✅ | 阶段不符 0/12 |
| golden/hand_black_collision | 手工 golden 逐阶段核对：全黑 2×2·1bit · 像素哈希相等的引用决策（手工 golden） | ✅ | 阶段不符 0/4 |
| golden/hand_interleave_b16 | 手工 golden 逐阶段核对：三通道交错 3×2·16bit · 极值差分与固定位宽（手工 golden） | ✅ | 阶段不符 0/18 |
| catalog/extreme_pairs_b8 | 目录样例三路径核对：2×2·8bit 最小/最大棋盘相邻 | ✅ | 地标 OK |
| catalog/big_boundary_b16 | 目录样例三路径核对：大样本 192×96×3·16bit 位宽边界与行回绕 | ✅ | 地标 OK |
| catalog/interleave_chan4_b12 | 目录样例三路径核对：48×32×4·12bit 四通道交错 | ✅ | 地标 OK |
| catalog/big_boundary_b64 | 目录样例三路径核对：大样本 48×16·64bit 全位宽边界（仅验收/CLI） | ✅ | 地标 OK |
| special/A-legal-restart | 行尾极值↔下行首回绕：合法逐行重启码流可被双解码器接受 | ✅ |  |
| special/A-missing-restart-isolation | 缺失重启种子：只拒绝块 1，余块前/反向恢复位级相等，下一条带首列正确 | ✅ | 正反位级一致=True |
| special/A-bad-seed-propagation-boundary | 重封坏种子：+1 误差在块内按左预测逐样本传播，下一条带首列与全行不受影响 | ✅ |  |
| special/B-black-collision-decision | 全黑小样像素哈希相等：按模式出处证据选择 继续预测 / 拒绝引用 | ✅ |  |
| special/C-entropy-rule-switch | 受控变异：GR↔固定位宽映射规则切换并重封，独立参照必须识别不一致 | ✅ |  |
| cuts/every-prefix/hand_wrap_restart | 任意前缀切断（0..399 每一字节）均被干净拒绝：hand_wrap_restart | ✅ | 切断异常 0 |
| cuts/every-prefix/hand_black_collision | 任意前缀切断（0..105 每一字节）均被干净拒绝：hand_black_collision | ✅ | 切断异常 0 |
| cuts/every-prefix/hand_interleave_b16 | 任意前缀切断（0..148 每一字节）均被干净拒绝：hand_interleave_b16 | ✅ | 切断异常 0 |
| cuts/random/big_boundary_b16 | 大样本确定性随机切断 40 处：全部干净拒绝并给出位置 | ✅ | 切断异常 0 |
| cuts/random/interleave_chan4_b12 | 大样本确定性随机切断 40 处：全部干净拒绝并给出位置 | ✅ | 切断异常 0 |
| cuts/random/big_boundary_b64 | 大样本确定性随机切断 39 处：全部干净拒绝并给出位置 | ✅ | 切断异常 0 |
| mutations/catalog/hand_wrap_restart | 受控变异目录 6 项（偏移定位+CRC/语义）：hand_wrap_restart | ✅ | 变异检出 6/6 |
| mutations/catalog/hand_black_collision | 受控变异目录 6 项（偏移定位+CRC/语义）：hand_black_collision | ✅ | 变异检出 6/6 |
| mutations/catalog/hand_interleave_b16 | 受控变异目录 6 项（偏移定位+CRC/语义）：hand_interleave_b16 | ✅ | 变异检出 6/6 |
| mutations/catalog/extreme_pairs_b8 | 受控变异目录 6 项（偏移定位+CRC/语义）：extreme_pairs_b8 | ✅ | 变异检出 6/6 |
| mutations/catalog/big_boundary_b16 | 受控变异目录 6 项（偏移定位+CRC/语义）：big_boundary_b16 | ✅ | 变异检出 6/6 |
| mutations/catalog/interleave_chan4_b12 | 受控变异目录 6 项（偏移定位+CRC/语义）：interleave_chan4_b12 | ✅ | 变异检出 6/6 |
| mutations/catalog/big_boundary_b64 | 受控变异目录 6 项（偏移定位+CRC/语义）：big_boundary_b64 | ✅ | 变异检出 6/6 |

## 3. 手工 golden 逐阶段核对（防共享错误锚点）

三张可人工推导的小图（行尾极值回绕 / 全黑 1bit 哈希碰撞 / 三通道 16bit 交错）
的预测值 P、规则、残差 d、映射 u、还原值均由裸算术工作表转录为 `catalog.py`
字面量，再由结构独立的 `forge.py` 打包成真实 IIC1；`reference.py` 以逐符号游标
重新解出同一批阶段。任一预测/映射规则被改动都会在此处产生字段不符。

### golden/hand_wrap_restart ✅

| 项 | 值 |
| --- | --- |
| 阶段数（golden/observed） | 12 / 12 |
| 阶段字面量不符数 | 0 |
| 参照还原==原图 | ✅ |
| 参照内容 CRC | ✅ |
| 生产解码器交叉 | `{"decoded_samples": 12, "crc_verified": true, "matches_original": true}` |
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

### golden/hand_interleave_b16 ✅

| 项 | 值 |
| --- | --- |
| 阶段数（golden/observed） | 18 / 18 |
| 阶段字面量不符数 | 0 |
| 参照还原==原图 | ✅ |
| 参照内容 CRC | ✅ |
| 生产解码器交叉 | `{"decoded_samples": 18, "crc_verified": true, "matches_original": true}` |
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

### mutations/catalog/extreme_pairs_b8 ✅ （6/6 检出）

| 变异 | 说明 | CRC | 字节偏移 | 位偏移 | 失败阶段 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| flip-magic | 翻转魔数首字节（无重封） | 不重封 | 0 | 0 | magic | 检出 |
| flip-hdr-predictor-raw | 翻转 HDR 预测模式位但不重封 CRC | 不重封 | 25 | 200 | chunk-crc | 检出 |
| flip-hdr-length | 伪造 HDR chunk 声明长度低字节（32→255，容器 walks 越界/错位） | 不重封 | 8 | 64 | chunk-payload | 检出 |
| flip-blk-index | 翻转首个 BLK 块索引字节（无重封） | 不重封 | 56 | 448 | chunk-crc | 检出 |
| flip-entropy-byte | 翻转熵区中部字节（无重封） | 不重封 | 69 | 552 | chunk-crc | 检出 |
| flip-trl-crc | 翻转 TRL CRC 首字节（无重封） | 不重封 | 130 | 1040 | chunk-crc | 检出 |

### mutations/catalog/big_boundary_b16 ✅ （6/6 检出）

| 变异 | 说明 | CRC | 字节偏移 | 位偏移 | 失败阶段 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| flip-magic | 翻转魔数首字节（无重封） | 不重封 | 0 | 0 | magic | 检出 |
| flip-hdr-predictor-raw | 翻转 HDR 预测模式位但不重封 CRC | 不重封 | 25 | 200 | chunk-crc | 检出 |
| flip-hdr-length | 伪造 HDR chunk 声明长度低字节（32→255，容器 walks 越界/错位） | 不重封 | 8 | 64 | chunk-crc | 检出 |
| flip-blk-index | 翻转首个 BLK 块索引字节（无重封） | 不重封 | 56 | 448 | chunk-crc | 检出 |
| flip-entropy-byte | 翻转熵区中部字节（无重封） | 不重封 | 4709 | 37672 | chunk-crc | 检出 |
| flip-trl-crc | 翻转 TRL CRC 首字节（无重封） | 不重封 | 111706 | 893648 | chunk-crc | 检出 |

### mutations/catalog/interleave_chan4_b12 ✅ （6/6 检出）

| 变异 | 说明 | CRC | 字节偏移 | 位偏移 | 失败阶段 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| flip-magic | 翻转魔数首字节（无重封） | 不重封 | 0 | 0 | magic | 检出 |
| flip-hdr-predictor-raw | 翻转 HDR 预测模式位但不重封 CRC | 不重封 | 25 | 200 | chunk-crc | 检出 |
| flip-hdr-length | 伪造 HDR chunk 声明长度低字节（32→255，容器 walks 越界/错位） | 不重封 | 8 | 64 | chunk-crc | 检出 |
| flip-blk-index | 翻转首个 BLK 块索引字节（无重封） | 不重封 | 56 | 448 | chunk-crc | 检出 |
| flip-entropy-byte | 翻转熵区中部字节（无重封） | 不重封 | 643 | 5144 | chunk-crc | 检出 |
| flip-trl-crc | 翻转 TRL CRC 首字节（无重封） | 不重封 | 9428 | 75424 | chunk-crc | 检出 |

### mutations/catalog/big_boundary_b64 ✅ （6/6 检出）

| 变异 | 说明 | CRC | 字节偏移 | 位偏移 | 失败阶段 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| flip-magic | 翻转魔数首字节（无重封） | 不重封 | 0 | 0 | magic | 检出 |
| flip-hdr-predictor-raw | 翻转 HDR 预测模式位但不重封 CRC | 不重封 | 25 | 200 | chunk-crc | 检出 |
| flip-hdr-length | 伪造 HDR chunk 声明长度低字节（32→255，容器 walks 越界/错位） | 不重封 | 8 | 64 | chunk-crc | 检出 |
| flip-blk-index | 翻转首个 BLK 块索引字节（无重封） | 不重封 | 56 | 448 | chunk-crc | 检出 |
| flip-entropy-byte | 翻转熵区中部字节（无重封） | 不重封 | 853 | 6824 | chunk-crc | 检出 |
| flip-trl-crc | 翻转 TRL CRC 首字节（无重封） | 不重封 | 6432 | 51456 | chunk-crc | 检出 |

## 5. 损坏输入的运行时间 / 内存上限探测

Worker 在导入解码器**之前**安装 `RLIMIT_CPU=5.0s`、`RLIMIT_AS=1024MB`，运行端另有 wall timeout=25.0s。

| 自检项 | 结果 |
| --- | --- |
| CPU 上限生效（死循环被 SIGXCPU 杀死，returncode=-24） | ✅ |
| 内存上限生效（分配触发 MemoryError/RLIMIT_AS） | ✅ |
| spin 探测 | `{"outcome": "worker-crash", "returncode": -24, "wall_s": 2.029}` |
| alloc 探测 | `{"outcome": "memory_limit", "allocated_mb": 80, "max_rss_kb": 91940}` |
| 所有损坏探测均在上限内终止 | ✅ |

| 探测 | 路径 | 结果 | 阶段 | 字节偏移 | 位偏移 | 耗时s | 峰值RSS KB | rc |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| missing-restart/ref | ref | rejected | seed | 156 | 1248 | 0.021 | 75892 | 0 |
| missing-restart/main | main | rejected |  |  |  | 0.023 | 75892 | 0 |
| bad-seed/ref-strict-crc | ref | rejected | content-crc | 375 | 3000 | 0.022 | 75892 | 0 |
| bad-seed/main | main | rejected |  |  |  | 0.023 | 75892 | 0 |
| black-mode-mut/ref | ref | decoded |  |  |  | 0.021 | 75892 | 0 |
| big16-prefix-cut/ref | ref | rejected | chunk-payload | 46572 |  | 0.023 | 75892 | 0 |
| b64-prefix-cut/ref | ref | rejected | chunk-payload | 1644 |  | 0.021 | 75892 | 0 |
| chan4-prefix-cut/main | main | rejected |  |  |  | 0.022 | 75892 | 0 |

## 6. 合法数据格式开销与压缩率（单独记录，仅含已验证样例）

| 样例 | 来源 | 规格 | 模式 | 原始RAW B | IIC B | 开销B | IIC/RAW | RAW/IIC | 容器含开销 bps | 熵载荷 bps | 块数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| extreme_pairs_b8 | main-encode | 2×2×1 B8 L0 | P3/golomb-rice/br1 | 4 | 134 | 130 | 33.5 | 0.029851 | 268.0 | 12.0 | 2 |
| big_boundary_b16 | main-encode | 192×96×3 B16 L0 | P3/golomb-rice/br8 | 110592 | 111710 | 1118 | 1.010109 | 0.989992 | 16.1617 | 16.0998 | 12 |
| interleave_chan4_b12 | main-encode | 48×32×4 B12 L0 | P3/golomb-rice/br4 | 12288 | 9432 | -2856 | 0.767578 | 1.302799 | 12.2812 | 11.875 | 8 |
| big_boundary_b64 | main-encode | 48×16×1 B64 L0 | P1/golomb-rice/br4 | 6144 | 6436 | 292 | 1.047526 | 0.95463 | 67.0417 | 64.9167 | 4 |
| hand_wrap_restart | forge-golden | 4×3×1 B8 L0 | P1/golomb-rice/br1 | 12 | 399 | 387 | 33.25 | 0.030075 | 266.0 | 164.6667 | 3 |
| hand_black_collision | forge-golden | 2×2×1 B1 L0 | P3/golomb-rice/br2 | 4 | 105 | 101 | 26.25 | 0.038095 | 210.0 | 2.0 | 1 |
| hand_interleave_b16 | forge-golden | 3×2×3 B16 L0 | P1/fixed-b+1/br2 | 36 | 148 | 112 | 4.111111 | 0.243243 | 65.7778 | 17.3333 | 1 |

说明：极小手工样例的容器/种子/块元数据固定开销占比很高，不代表压缩效率；
大样本 `big_boundary_b16` 与 `interleave_chan4_b12` 的比率反映真实压缩表现。

## 7. 宽矩阵覆盖

共 168 个 tiny 组合：位宽 B∈{1,2,8,10,12,16,32,64}、通道 C∈{1,2,3,4}、两种布局、5 种预测器、两种熵路径、block_rows∈{1,3}；每个组合都要求 主编码→主解码→独立参照解码→逐样本一致→内容CRC。

矩阵全部通过。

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
| golden-hand_wrap_restart | [重建种子] 行尾极值↔下行首像素回绕 · 合法逐行重启（手工 golden） | reports/acceptance/bundles/golden-hand_wrap_restart | outcome=all-stages-match |
| golden-hand_black_collision | [重建种子] 全黑 2×2·1bit · 像素哈希相等的引用决策（手工 golden） | reports/acceptance/bundles/golden-hand_black_collision | outcome=all-stages-match |
| golden-hand_interleave_b16 | [重建种子] 三通道交错 3×2·16bit · 极值差分与固定位宽（手工 golden） | reports/acceptance/bundles/golden-hand_interleave_b16 | outcome=all-stages-match |
| wrap-missing-restart | 失败种子：回绕图缺失块1历史种子 | reports/acceptance/bundles/wrap-missing-restart | outcome=block-isolated, rejected_block=1, stage=seed, byte_offset=156, bit_offset=1248 |
| wrap-bad-seed-propagation | 失败种子：块1种子 0→1（重封CRC）传播边界 | reports/acceptance/bundles/wrap-bad-seed-propagation | outcome=grid-diverge-then-content-crc |
| black-mode-collision | 失败种子：全黑流预测模式 3→1 重封（哈希碰撞决策） | reports/acceptance/bundles/black-mode-collision | outcome=provenance-reject, bit_offset=200 |

