"""Render the machine-readable acceptance report into a reproducible Markdown
report with check tables, mutation offsets, bounded-probe results and the
separate format-overhead/compression metrics section.
"""

from __future__ import annotations

from typing import Any


def _esc(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "✅" if value else "❌"
    if isinstance(value, (dict, list)):
        import json

        return "`" + json.dumps(value, ensure_ascii=False, default=str)[:180].replace("|", "\\|") + "`"
    return str(value).replace("|", "\\|").replace("\n", " ")


def table(rows: list[list[Any]], headers: list[str]) -> str:
    out = ["| " + " | ".join(headers) + " |",
           "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        out.append("| " + " | ".join(_esc(v) for v in row) + " |")
    return "\n".join(out)


def render_markdown(report: dict[str, Any], *, bundle_index: list[dict[str, Any]] | None = None) -> str:
    s = report["summary"]
    lines: list[str] = []
    lines.append("# IIC1 独立验收报告")
    lines.append("")
    lines.append(f"- 报告 schema：`{report['schema']}`")
    lines.append(f"- 生成时间（UTC）：{report['generated_at']}")
    lines.append(f"- 验收层版本：`{report['acceptance_version']}`；运行模式：**{report['mode']}**")
    lines.append(f"- 环境：Python {report['environment']['python']} / {report['environment']['platform']}")
    lines.append(f"- 耗时：{s['elapsed_s']}s")
    verdict = "**通过（ALL GREEN）**" if s["ok"] else "**存在失败（见末尾 Failure 列表）**"
    lines.append(f"- 总体结论：{verdict}")
    lines.append("")
    lines.append("## 1. 总览")
    lines.append("")
    lines.append(table([
        ["检查项总数", s["checks_total"]],
        ["通过", s["checks_passed"]],
        ["失败", s["checks_failed"]],
        ["矩阵组合", f"{s['matrix']['passed']}/{s['matrix']['total']} 通过（失败 {s['matrix']['failed']}）"],
        ["资源上限自检", "通过" if s["bounded_passed"] else "失败"],
        ["已验证成功样例（白名单）", ", ".join(s["verified_sample_ids"])],
        ["可重建种子数", report.get("seed_count", 0)],
    ], ["指标", "值"]))
    lines.append("")
    lines.append("> 只有完整通过三路径核对（手工 golden 阶段 / 独立参照 / 生产解码器）的样例")
    lines.append("> 才进入 `verified_sample_ids` 与第 6 节开销指标；未验证图片不混入成功样本。")
    lines.append("")

    lines.append("## 2. 检查明细")
    lines.append("")
    rows = []
    for c in report["checks"]:
        ev = c.get("evidence", {})
        extra = []
        if "stage_mismatches" in ev:
            extra.append(f"阶段不符 {ev['stage_mismatches']}/{ev['stage_count_expected']}")
        if "anomaly_count" in ev:
            extra.append(f"切断异常 {ev['anomaly_count']}")
        if "mutation_count" in ev:
            extra.append(f"变异检出 {ev['detected']}/{ev['mutation_count']}")
        if "landmarks_ok" in ev:
            extra.append(f"地标 {'OK' if ev['landmarks_ok'] else 'BAD'}")
        if "reverse_bit_equal" in ev:
            extra.append(f"正反位级一致={ev['reverse_bit_equal']}")
        if "detected" in ev and isinstance(ev["detected"], bool):
            extra.append(f"检出={ev['detected']}")
        rows.append([c["check_id"], c["title"], c["passed"], "; ".join(extra)])
    lines.append(table(rows, ["check_id", "检查", "结果", "关键证据"]))
    lines.append("")

    lines.append("## 3. 手工 golden 逐阶段核对（防共享错误锚点）")
    lines.append("")
    lines.append("三张可人工推导的小图（行尾极值回绕 / 全黑 1bit 哈希碰撞 / 三通道 16bit 交错）")
    lines.append("的预测值 P、规则、残差 d、映射 u、还原值均由裸算术工作表转录为 `catalog.py`")
    lines.append("字面量，再由结构独立的 `forge.py` 打包成真实 IIC1；`reference.py` 以逐符号游标")
    lines.append("重新解出同一批阶段。任一预测/映射规则被改动都会在此处产生字段不符。")
    lines.append("")
    for c in report["checks"]:
        if c["check_id"].startswith("golden/"):
            ev = c["evidence"]
            lines.append(f"### {c['check_id']} {'✅' if c['passed'] else '❌'}")
            lines.append("")
            lines.append(table([
                ["阶段数（golden/observed）", f"{ev['stage_count_expected']} / {ev['stage_count_observed']}"],
                ["阶段字面量不符数", ev["stage_mismatches"]],
                ["参照还原==原图", ev["ref_samples_match_original"]],
                ["参照内容 CRC", ev["ref_content_crc_ok"]],
                ["生产解码器交叉", _esc(ev.get("main_crossdecode"))],
                ["流字节数", ev["stream_bytes"]],
            ], ["项", "值"]))
            if ev.get("first_mismatches"):
                lines.append("")
                lines.append("首批不符：")
                for mm in ev["first_mismatches"][:6]:
                    lines.append(f"- stage {mm['stage_index']}: golden=`{mm['golden']}` observed=`{mm['observed']}`")
            lines.append("")

    lines.append("## 4. 受控码流变异与失败偏移")
    lines.append("")
    lines.append("所有变异记录精确字节/位偏移；原始篡改不重封 CRC（应在 chunk CRC/容器阶段拒绝），")
    lines.append("语义变异重封受影响 chunk CRC（容器自洽，考验解码/出处/内容核对）。")
    lines.append("")
    for c in report["checks"]:
        if c["check_id"].startswith("mutations/catalog/"):
            ev = c["evidence"]
            lines.append(f"### {c['check_id']} {'✅' if c['passed'] else '❌'} "
                         f"（{ev['detected']}/{ev['mutation_count']} 检出）")
            lines.append("")
            mrows = []
            for m in ev["mutations"]:
                inj = m.get("injection", {})
                ref = m.get("ref", {})
                loc = ref.get("location") or m.get("observed_location") or {}
                off = inj.get("byte_offset", loc.get("byte_offset"))
                bit = inj.get("bit_offset", loc.get("bit_offset"))
                stage = loc.get("stage") or ("decoded" if ref.get("outcome") == "decoded" else "")
                mrows.append([
                    m.get("mutation_id"), m.get("description", "")[:46],
                    "重封" if inj.get("crc_resealed") else "不重封",
                    off, bit, stage,
                    "检出" if m.get("detected") else "**未检出**",
                ])
            lines.append(table(mrows, ["变异", "说明", "CRC", "字节偏移", "位偏移", "失败阶段", "结论"]))
            lines.append("")

    lines.append("## 5. 损坏输入的运行时间 / 内存上限探测")
    lines.append("")
    b = report["bounded"]
    cfg = b["limits_config"]
    lines.append(f"Worker 在导入解码器**之前**安装 `RLIMIT_CPU={cfg['cpu_seconds']}s`、"
                 f"`RLIMIT_AS={cfg['memory_mb']}MB`，运行端另有 wall timeout={cfg['wall_seconds']}s。")
    lines.append("")
    st = b["limit_selftest"]
    lines.append(table([
        ["CPU 上限生效（死循环被 SIGXCPU 杀死，returncode=-24）", st["cpu_limit_enforced"]],
        ["内存上限生效（分配触发 MemoryError/RLIMIT_AS）", st["memory_limit_enforced"]],
        ["spin 探测", _esc({k: st["spin_probe"].get(k) for k in
                            ("outcome", "returncode", "wall_s")})],
        ["alloc 探测", _esc({k: st["alloc_probe"].get(k) for k in
                             ("outcome", "allocated_mb", "max_rss_kb")})],
        ["所有损坏探测均在上限内终止", b["all_probes_terminated_under_limits"]],
    ], ["自检项", "结果"]))
    lines.append("")
    prow = []
    for p in b["probes"]:
        err = p.get("error") if isinstance(p.get("error"), dict) else {}
        prow.append([
            p.get("probe_name"), p.get("probe"), p.get("outcome"),
            err.get("stage", ""), err.get("byte_offset", ""), err.get("bit_offset", ""),
            p.get("wall_s"), p.get("max_rss_kb", ""), p.get("returncode", ""),
        ])
    lines.append(table(prow, ["探测", "路径", "结果", "阶段", "字节偏移", "位偏移", "耗时s", "峰值RSS KB", "rc"]))
    lines.append("")

    lines.append("## 6. 合法数据格式开销与压缩率（单独记录，仅含已验证样例）")
    lines.append("")
    mrows = []
    for m in report["metrics"]:
        mrows.append([
            m["case_id"], m.get("origin"),
            f"{m['image']['width']}×{m['image']['height']}×{m['image']['channels']} B{m['image']['bits']} "
            f"L{m['image']['layout']}",
            f"P{m['predictor']}/{m['entropy_name']}/br{m['block_rows']}",
            m["raw_canonical_bytes"], m["iic_bytes"], m["overhead_bytes"],
            m["iic_over_raw_ratio"], m["compression_ratio_raw_over_iic"],
            m["total_bits_per_sample_container_inclusive"], m.get("entropy_bits_per_sample", ""),
            m.get("blocks", ""),
        ])
    lines.append(table(mrows, [
        "样例", "来源", "规格", "模式", "原始RAW B", "IIC B", "开销B",
        "IIC/RAW", "RAW/IIC", "容器含开销 bps", "熵载荷 bps", "块数"]))
    lines.append("")
    lines.append("说明：极小手工样例的容器/种子/块元数据固定开销占比很高，不代表压缩效率；")
    lines.append("大样本 `big_boundary_b16` 与 `interleave_chan4_b12` 的比率反映真实压缩表现。")
    lines.append("")

    lines.append("## 7. 宽矩阵覆盖")
    lines.append("")
    mx = report["matrix"]
    lines.append(f"共 {mx['total']} 个 tiny 组合：位宽 B∈{{1,2,8,10,12,16,32,64}}、"
                 f"通道 C∈{{1,2,3,4}}、两种布局、5 种预测器、两种熵路径、block_rows∈{{1,3}}；"
                 f"每个组合都要求 主编码→主解码→独立参照解码→逐样本一致→内容CRC。")
    lines.append("")
    if mx["failures"]:
        lines.append("矩阵失败：")
        for f in mx["failures"]:
            lines.append(f"- {f.get('label')}: {f.get('error_type', '')} {f.get('message', '')}")
    else:
        lines.append("矩阵全部通过。")
    lines.append("")

    lines.append("## 8. 失败种子与复现")
    lines.append("")
    lines.append("每个种子是单个 `seed.json`（schema `iic-acceptance-seed/1`），内嵌原始图样本与")
    lines.append("确定性码流构建描述；重建命令：")
    lines.append("")
    lines.append("```bash")
    lines.append("python3 -m acceptance.rebuild reports/acceptance/bundles/<seed_id> --out /tmp/rebuilt")
    lines.append("python3 -m acceptance.run --out reports/acceptance   # 重新生成整份报告与 bundle")
    lines.append("python3 -m unittest tests.test_acceptance -v            # 验收测试")
    lines.append("python3 tools/mutation_drill.py                        # 主实现变异演练（自动恢复）")
    lines.append("```")
    lines.append("")
    if bundle_index:
        brows = [[b["seed_id"], b.get("title", ""), b.get("path", ""),
                  ", ".join(f"{k}={v}" for k, v in b.get("expect_summary", {}).items())]
                 for b in bundle_index]
        lines.append(table(brows, ["种子 ID", "标题", "Bundle 路径", "期望要点"]))
        lines.append("")

    if report.get("failures"):
        lines.append("## 9. 失败明细（复算入口）")
        lines.append("")
        for f in report["failures"]:
            lines.append(f"### ❌ {f['check_id']} — {f['title']}")
            lines.append("")
            lines.append("```json")
            import json

            lines.append(json.dumps(f["evidence"], ensure_ascii=False, indent=2, default=str)[:6000])
            lines.append("```")
            lines.append("")
    return "\n".join(lines) + "\n"
