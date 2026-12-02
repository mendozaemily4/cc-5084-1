#!/usr/bin/env python3
"""Code-mutation drill for the IIC1 independent acceptance layer.

The stream-level mutations live in ``acceptance/mutate.py`` (they tamper with
``.iic`` bytes and re-seal CRCs). This drill performs the complementary
*source-code* drill required by the acceptance task:

1. back up the exact bytes of the production codec target files;
2. apply one small, single-occurrence text mutant to
   ``intimg/entropy.py`` (residual mapping rule) or
   ``intimg/predictors.py`` (prediction rule);
3. run the acceptance suite in a fresh subprocess against the mutated tree;
4. assert the mutant is killed (suite exit non-zero and/or report
   ``summary.ok == false``) and record the failing check ids;
5. restore the original bytes in a ``finally`` block and verify restoration
   with SHA-256 plus ``git diff --quiet`` on the targeted files.

The drill writes ``reports/acceptance/mutation-drill.json`` and
``mutation-drill.md``; each run's full report lands under
``reports/acceptance/mutation-drill-runs/<mutant-id>/``.

Usage::

    python3 tools/mutation_drill.py            # quick suite per mutant
    python3 tools/mutation_drill.py --full     # full suite per mutant
    python3 tools/mutation_drill.py --report-dir /tmp/drill
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPORT_DIR = ROOT / "reports" / "acceptance"
DRILL_SCHEMA = "iic-mutation-drill/1"


@dataclass(frozen=True)
class CodeMutant:
    mid: str
    title: str
    detail: str
    file_rel: str
    old: str
    new: str
    rule_family: str
    # Check-id substrings expected to show up among the failures.
    expected_failure_families: tuple[str, ...]


MUTANTS: tuple[CodeMutant, ...] = (
    CodeMutant(
        mid="code-zigzag-odd-offbyone",
        title="残差映射规则变异：zigzag 奇数反映射少减 1",
        detail="unmap_residual 奇数分支由 -((u>>1)+1) 改为 -(u>>1)，"
               "所有负残差还原值产生 -1 偏差；独立参照解码器使用自有映射，"
               "必须在 golden/catalog/matrix 中识别不一致。",
        file_rel="intimg/entropy.py",
        old="    if u & 1:\n        return -((u >> 1) + 1)\n",
        new="    if u & 1:\n        return -(u >> 1)\n",
        rule_family="residual-mapping",
        expected_failure_families=("golden/hand_wrap_restart", "catalog/", "matrix"),
    ),
    CodeMutant(
        mid="code-left-predictor-plus-one",
        title="预测规则变异：左邻预测返回值被 +1",
        detail="predict_at 的 PRED_LEFT 分支在有左邻时返回 left+1；"
               "手工 golden 回绕流的逐阶段字面量由独立参照核对，"
               "生产解码器对独立锻造码流的交叉解码必然失配。",
        file_rel="intimg/predictors.py",
        old="    if mode == PRED_LEFT:\n        if left is not None:\n            return left\n",
        new="    if mode == PRED_LEFT:\n        if left is not None:\n            return left + 1\n",
        rule_family="predictor-rule",
        expected_failure_families=("golden/hand_wrap_restart", "catalog/", "matrix"),
    ),
    CodeMutant(
        mid="code-paeth-first-choice-to-tl",
        title="预测规则变异：Paeth 首选左邻 a 时改取左上角 c",
        detail="paeth() 第一判定分支（pa<=pb 且 pa<=pc，正确选择 a）被改为返回 c；"
               "主编码矩阵中 Paeth 样例由生产路径编码/解码自洽，"
               "但结构不同的独立参照按正确 Paeth 规则重解码，必须出现重建分歧。",
        file_rel="intimg/predictors.py",
        old="    if pa <= pb and pa <= pc:\n        return a\n",
        new="    if pa <= pb and pa <= pc:\n        return c\n",
        rule_family="predictor-rule",
        expected_failure_families=("matrix", "catalog/"),
    ),
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_clean(paths: list[Path]) -> bool:
    proc = subprocess.run(
        ["git", "diff", "--quiet", "--", *[str(p.relative_to(ROOT)) for p in paths]],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    return proc.returncode == 0


def run_suite_subprocess(out_dir: Path, *, quick: bool, timeout_s: int = 420) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "acceptance.run", "--out", str(out_dir)]
    if quick:
        cmd.append("--quick")
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing_pp if existing_pp else "")
    log_path = out_dir / "drill-run.log"
    t0 = time.perf_counter()
    try:
        with log_path.open("wb") as log_fh:
            proc = subprocess.run(
                cmd, cwd=str(ROOT), env=env, stdout=log_fh,
                stderr=subprocess.STDOUT, timeout=timeout_s,
            )
        rc = proc.returncode
        timed_out = False
        stderr_tail = ""
    except subprocess.TimeoutExpired as exc:
        rc = -1
        timed_out = True
        stderr_tail = f"suite subprocess exceeded {timeout_s}s"
        if exc.stdout:
            try:
                log_path.write_bytes(exc.stdout if isinstance(exc.stdout, bytes)
                                     else str(exc.stdout).encode())
            except OSError:
                pass
    wall_s = round(time.perf_counter() - t0, 2)

    report_path = out_dir / "acceptance-report.json"
    report: dict[str, Any] | None = None
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            report = None
    log_tail = ""
    if log_path.exists():
        log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
    return {
        "returncode": rc,
        "wall_s": wall_s,
        "timed_out": timed_out,
        "report_exists": report is not None,
        "report_summary": (report or {}).get("summary"),
        "failed_check_ids": [f.get("check_id") for f in (report or {}).get("failures", [])],
        "log_tail": log_tail if rc != 0 or report is None else "",
        "stderr_tail": stderr_tail,
    }


def family_hits(failed_ids: list[str], families: tuple[str, ...]) -> dict[str, bool]:
    return {fam: any(fid and fam in fid for fid in failed_ids) for fam in families}


def render_markdown(drill: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 代码变异演练报告（mutation drill）")
    lines.append("")
    lines.append(f"- 报告 schema：`{DRILL_SCHEMA}`")
    lines.append(f"- 生成时间：{drill['generated_at']}")
    lines.append(f"- Python：{drill['environment']['python']} · {drill['environment']['platform']}")
    lines.append(f"- 套件模式：`{drill['mode']}`（{'快速' if drill['quick'] else '完整'}）")
    lines.append(f"- 基线（未变异树）：rc={drill['baseline']['returncode']}，"
                 f"summary.ok={drill['baseline']['report_summary']['ok'] if drill['baseline']['report_summary'] else 'n/a'}")
    lines.append(f"- 变异体数量：{len(drill['mutants'])}；全部被杀死：**{drill['all_killed']}**；"
                 f"代码全部恢复并校验：**{drill['all_restored']}**")
    lines.append("")
    lines.append("## 演练方法")
    lines.append("")
    lines.append("对生产源码做单处、出现次数断言为 1 的文本变异，随后在全新子进程运行 "
                 "`python3 -m acceptance.run`；验收套件包含三条互不等价的核对路径"
                 "（手工 golden 字面量、独立标准库参照解码器、生产解码器交叉验证）与"
                 "168/20 组矩阵。变异体被杀死的判据：套件进程退出码非 0 或 "
                 "`acceptance-report.json` 的 `summary.ok=false`。每个变异体在 "
                 "`finally` 中按备份字节原样恢复，并以 SHA-256 与 "
                 "`git diff --quiet` 双重确认。")
    lines.append("")
    lines.append("## 变异体结果")
    lines.append("")
    lines.append("| 变异体 | 规则族 | 目标文件 | 套件 rc | 耗时 s | 杀死 | 命中的预期失败族 | 恢复校验 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for m in drill["mutants"]:
        hits = m["family_hits"]
        hit_text = ", ".join(f"{k}={'是' if v else '否'}" for k, v in hits.items()) or "-"
        restore = "sha256+git 一致" if m["restore_verified"] else "**恢复失败**"
        lines.append(
            f"| `{m['mid']}` | {m['rule_family']} | `{m['file_rel']}` "
            f"| {m['run']['returncode']} | {m['run']['wall_s']} "
            f"| {'✅' if m['killed'] else '❌'} | {hit_text} | {restore} |"
        )
    lines.append("")
    for m in drill["mutants"]:
        lines.append(f"### {m['mid']} — {m['title']}")
        lines.append("")
        lines.append(f"{m['detail']}")
        lines.append("")
        lines.append(f"- 锚点替换：`{m['old'].strip()}` → `{m['new'].strip()}`")
        lines.append(f"- 变异前 SHA-256：`{m['original_sha256']}`")
        lines.append(f"- 变异后 SHA-256：`{m['mutant_sha256']}`")
        lines.append(f"- 恢复后 SHA-256：`{m['restored_sha256']}`")
        lines.append(f"- 运行目录：`{m['run_dir']}`（含 `acceptance-report.json` 与 `drill-run.log`）")
        run = m["run"]
        summary = run.get("report_summary") or {}
        lines.append(f"- 套件汇总：检查 {summary.get('checks_passed')}/{summary.get('checks_total')} 通过；"
                     f"矩阵 { (summary.get('matrix') or {}).get('passed') }/"
                     f"{ (summary.get('matrix') or {}).get('total') }；ok={summary.get('ok')}")
        failed = run.get("failed_check_ids") or []
        if failed:
            lines.append("- 失败检查 ID：")
            for fid in failed[:25]:
                lines.append(f"  - `{fid}`")
            if len(failed) > 25:
                lines.append(f"  - …其余 {len(failed) - 25} 条见报告 JSON")
        else:
            lines.append("- 失败检查 ID：（报告未记录 failures；查看 `drill-run.log`）")
        if run.get("log_tail"):
            lines.append("")
            lines.append("<details><summary>套件日志尾部</summary>")
            lines.append("")
            lines.append("```text")
            lines.append(run["log_tail"][-1800:])
            lines.append("```")
            lines.append("")
            lines.append("</details>")
        lines.append("")
    lines.append("## 结论")
    lines.append("")
    if drill["ok"]:
        lines.append("所有代码变异体均被独立验收层识别（套件失败并给出检查 ID），"
                     "且目标源码已逐字节恢复、SHA-256 与 git 工作区校验一致。"
                     "这证明验收测试不是让同一套预测/映射函数自编码自解码而共享错误。")
    else:
        lines.append("**演练未完全通过**：存在未被杀死的变异体或恢复校验失败，"
                     "请检查上方记录与 `mutation-drill.json`；目标文件可能已由脚本"
                     "在 finally 中恢复，但仍需人工执行 `git diff -- intimg/` 确认。")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mutate production codec source and prove acceptance kills it.")
    ap.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR),
                    help="directory for mutation-drill.json/md and run subdirectories")
    ap.add_argument("--full", action="store_true", help="run the full acceptance suite per mutant")
    args = ap.parse_args(argv)

    quick = not args.full
    report_dir = Path(args.report_dir)
    runs_root = report_dir / "mutation-drill-runs"
    runs_root.mkdir(parents=True, exist_ok=True)

    targets = sorted({ROOT / m.file_rel for m in MUTANTS})
    backups: dict[Path, bytes] = {p: p.read_bytes() for p in targets}
    original_shas = {p: sha256_bytes(b) for p, b in backups.items()}

    pre_clean = git_clean(targets)
    if not pre_clean:
        print("REFUSE: target files already have uncommitted changes; "
              "commit or stash them before the drill:")
        subprocess.run(["git", "status", "--porcelain", "--",
                        *[str(p.relative_to(ROOT)) for p in targets]], cwd=str(ROOT))
        return 2

    # Anchor sanity: every replacement must match exactly once on the clean tree.
    for m in MUTANTS:
        text = (ROOT / m.file_rel).read_text(encoding="utf-8")
        count = text.count(m.old)
        if count != 1:
            print(f"REFUSE: mutant {m.mid!r} anchor occurs {count} times (expected 1) in {m.file_rel}")
            return 2

    from datetime import datetime, timezone

    def now_iso() -> str:
        return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    drill: dict[str, Any] = {
        "schema": DRILL_SCHEMA,
        "generated_at": now_iso(),
        "acceptance_version": "iic-acceptance",
        "mode": "quick" if quick else "full",
        "quick": quick,
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
        },
        "pre_drill_git_clean": pre_clean,
        "targets": {str(p.relative_to(ROOT)): original_shas[p] for p in targets},
        "baseline": {},
        "mutants": [],
        "all_killed": False,
        "all_restored": False,
        "ok": False,
    }

    def restore_all() -> dict[Path, bool]:
        status: dict[Path, bool] = {}
        for p, blob in backups.items():
            p.write_bytes(blob)
            status[p] = sha256_bytes(p.read_bytes()) == original_shas[p]
        return status

    try:
        # Baseline on the clean tree.
        baseline_dir = runs_root / "_baseline"
        print(f"[drill] baseline suite ({'quick' if quick else 'full'}) ...", flush=True)
        baseline_run = run_suite_subprocess(baseline_dir, quick=quick)
        drill["baseline"] = baseline_run
        bs = baseline_run.get("report_summary") or {}
        baseline_ok = baseline_run["returncode"] == 0 and bs.get("ok") is True
        print(f"[drill] baseline rc={baseline_run['returncode']} ok={bs.get('ok')} "
              f"({baseline_run['wall_s']}s)", flush=True)
        if not baseline_ok:
            print("[drill] baseline acceptance suite is not green; refusing to judge mutants.")
            drill["ok"] = False
            _write_reports(drill, report_dir)
            return 3

        for m in MUTANTS:
            target = ROOT / m.file_rel
            original_bytes = backups[target]
            original_sha = original_shas[target]
            run_dir = runs_root / m.mid
            print(f"[drill] applying mutant {m.mid} -> {m.file_rel}", flush=True)
            record: dict[str, Any] = {
                **asdict(m),
                "run_dir": str(run_dir.relative_to(ROOT)) if run_dir.is_relative_to(ROOT) else str(run_dir),
                "original_sha256": original_sha,
                "mutant_sha256": None,
                "restored_sha256": None,
                "restore_verified": False,
                "killed": False,
                "family_hits": {},
                "run": None,
            }
            mutated_applied = False
            try:
                text = target.read_text(encoding="utf-8")
                if text.count(m.old) != 1:
                    raise RuntimeError(f"anchor count changed to {text.count(m.old)}")
                target.write_bytes(text.replace(m.old, m.new, 1).encode("utf-8"))
                mutated_applied = True
                record["mutant_sha256"] = sha256_bytes(target.read_bytes())

                run = run_suite_subprocess(run_dir, quick=quick)
                record["run"] = run
                failed_ids = run.get("failed_check_ids") or []
                record["family_hits"] = family_hits(failed_ids, m.expected_failure_families)
                summary = run.get("report_summary") or {}
                killed = (
                    run["returncode"] != 0
                    or summary.get("ok") is False
                    or bool(failed_ids)
                )
                record["killed"] = bool(killed)
                print(f"[drill] {m.mid}: rc={run['returncode']} "
                      f"summary_ok={summary.get('ok')} failed_checks={len(failed_ids)} "
                      f"killed={killed} ({run['wall_s']}s)", flush=True)
                if failed_ids:
                    print(f"[drill]   first failures: {failed_ids[:6]}", flush=True)
            except Exception as exc:  # noqa: BLE001 - drill must always restore
                record["run"] = record["run"] or {
                    "returncode": -999, "wall_s": 0.0, "timed_out": False,
                    "report_exists": False, "report_summary": None,
                    "failed_check_ids": [], "log_tail": "", "stderr_tail": repr(exc),
                }
                print(f"[drill] {m.mid} drill harness error: {exc!r}", flush=True)
            finally:
                if mutated_applied or target.read_bytes() != original_bytes:
                    target.write_bytes(original_bytes)
                restored_sha = sha256_bytes(target.read_bytes())
                record["restored_sha256"] = restored_sha
                git_after = git_clean(targets)
                record["restore_verified"] = restored_sha == original_sha and git_after
                print(f"[drill] {m.mid} restored; sha_match={restored_sha == original_sha} "
                      f"git_clean={git_after}", flush=True)
            drill["mutants"].append(record)

        restore_status = restore_all()
        drill["all_restored"] = all(restore_status.values()) and git_clean(targets)
        drill["all_killed"] = all(m["killed"] for m in drill["mutants"])
        drill["ok"] = bool(baseline_ok and drill["all_killed"] and drill["all_restored"])
        _write_reports(drill, report_dir)
        print("=" * 72)
        print(f"[drill] all_killed={drill['all_killed']} all_restored={drill['all_restored']} "
              f"ok={drill['ok']}")
        print(f"[drill] report: {report_dir / 'mutation-drill.md'}")
        print("=" * 72)
        return 0 if drill["ok"] else 1
    finally:
        # Absolute safety net: never leave a mutant in the production tree.
        for p, blob in backups.items():
            try:
                if p.read_bytes() != blob:
                    p.write_bytes(blob)
                    print(f"[drill] safety restore: {p.relative_to(ROOT)}", flush=True)
            except OSError:
                pass


def _write_reports(drill: dict[str, Any], report_dir: Path) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "mutation-drill.json").write_text(
        json.dumps(drill, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (report_dir / "mutation-drill.md").write_text(render_markdown(drill), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
