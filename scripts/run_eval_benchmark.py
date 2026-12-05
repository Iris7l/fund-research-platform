#!/usr/bin/env python3
"""
400 条黄金问答集【100% 真实在线大模型】批量验证与对照实验脚本 (scripts/run_eval_benchmark.py)
严格要求：
  - 强制 `use_live_llm=True, allow_offline_fallback=False`，严禁任何离线规则冒充大模型结果！
  - 每一道测试题均真实调用配置的在线模型 API 生成 SQL 或拒答 JSON，并记录 `llm_backend`、`llm_latency_ms` 与原始生成 SQL。
  - 对照评估：
      * Baseline v1 (RAW_SCHEMA_LLM) : 同一在线大模型，仅注入原始表结构 (CREATE TABLE 列名)
      * Enhanced v2 (GOVERNED_LLM)   : 同一在线大模型，注入多源语义字典、主体别名链接、枚举值约束、SQL自愈与跨业态口径拆表护栏
"""
import argparse
import concurrent.futures
import json
import hashlib
from pathlib import Path
import os
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

from app.nl2sql_engine import answer_question  # noqa: E402

DB_PATH = os.path.join(BASE_DIR, "data", "drc_research.db")
REPORT_MD_PATH = os.path.join(BASE_DIR, "docs", "evaluation_and_optimization.md")
LIVE_LOG_JSON = os.path.join(BASE_DIR, "data", "live_llm_eval_details.json")


def _eval_single_case(c: dict, mode: str, pace_sleep: float = 1.9) -> dict:
    if pace_sleep > 0:
        time.sleep(pace_sleep)
    res = answer_question(c["question"], mode=mode, use_live_llm=True, allow_offline_fallback=False,
                          prefer_verified_lookup=False, include_nl_summary=False)
    used_live = bool(res.get("used_live_llm"))
    ok_flag = bool(res.get("ok")) and used_live

    from scripts.strict_answers import read_result, warning_ok
    from contextlib import closing
    is_unans=bool(c['is_unanswerable_guard'])
    with closing(sqlite3.connect(DB_PATH)) as conn:
        matches,detail=read_result(conn,c,res)
    num_ok=ok_flag and matches
    refusal_ok=is_unans and num_ok
    req_warn=bool(c['requires_caliber_warning'])
    w_ok=warning_ok(c,res)

    case_all_ok = ok_flag and num_ok and w_ok
    return {
        "case_id": c["case_id"],
        "category": c["category"],
        "question": c["question"],
        "mode": mode,
        "used_live_llm": used_live,
        "strict_detail": detail,
        "llm_backend": res.get("llm_backend", ""),
        "llm_latency_ms": res.get("llm_latency_ms", 0),
        "intent": res.get("intent", ""),
        "sql": res.get("sql", ""),
        "row_count": len(res.get("facts", [])),
        "is_unans": is_unans,
        "req_warn": req_warn,
        "ok": ok_flag,
        "num_ok": num_ok,
        "warn_ok": w_ok,
        "refusal_ok": refusal_ok,
        "all_ok": case_all_ok,
        "error": res.get("error", ""),
    }


def _ckpt_path(mode: str) -> str:
    from scripts.strict_answers import VERSION
    import hashlib
    with open(os.path.join(BASE_DIR,'data','golden_qa_225.json'),'rb') as catalog:
        fingerprint = hashlib.sha256(catalog.read()).hexdigest()[:12]
    from app.llm_gateway import gateway
    provider=hashlib.sha256(str((gateway.resolve_active_backend(),gateway.config.openai_model,gateway.config.gemini_model)).encode()).hexdigest()[:10]
    return os.path.join(BASE_DIR,'data',f'.eval_{mode}_{VERSION}_{provider}_{fingerprint}.jsonl')


def _load_ckpt(mode: str) -> dict[str, dict]:
    p = _ckpt_path(mode)
    done: dict[str, dict] = {}
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                obj = json.loads(s)
                if obj.get("used_live_llm"):
                    done[obj["case_id"]] = obj
    return done


def evaluate_mode(cases: list[dict], mode: str, workers: int = 2, max_seconds: int = 470, t_global_start: float = 0.0) -> tuple[dict | None, list[dict], bool]:
    t_start = time.time()
    if not t_global_start:
        t_global_start = t_start

    done_map = _load_ckpt(mode)
    pending = [c for c in cases if c["case_id"] not in done_map]
    print(
        f"\n>>> LIVE LLM [{mode}]: {len(done_map)}/{len(cases)} already verified in checkpoint, {len(pending)} remaining (workers={workers})...",
        flush=True,
    )

    timed_out = False
    if pending:
        ckpt_f = open(_ckpt_path(mode), "a", encoding="utf-8")
        pace = 1.6 if workers == 2 else 1.1
        idx = 0
        while idx < len(pending):
            if (time.time() - t_global_start) >= max_seconds:
                timed_out = True
                print(f"  [{mode}] Reached chunk budget ({max_seconds}s) cleanly at {len(done_map)}/{len(cases)}. Ready to resume next chunk.", flush=True)
                break
            batch = pending[idx : idx + workers]
            idx += len(batch)
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                batch_res = list(pool.map(lambda c: _eval_single_case(c, mode, pace_sleep=pace), batch))
            for r in batch_res:
                if r["used_live_llm"]:
                    done_map[r["case_id"]] = r
                    ckpt_f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    ckpt_f.flush()
            if len(done_map) % 20 == 0 or len(done_map) == len(cases):
                vals = list(done_map.values())
                cur_pass = sum(1 for x in vals if x["all_ok"])
                avg_ms = sum(x["llm_latency_ms"] for x in vals) / max(1, len(vals))
                print(
                    f"  [{mode}] Verified {len(done_map)}/{len(cases)} | Live Pass={cur_pass}/{len(done_map)} ({cur_pass*100/max(1,len(done_map)):.1f}%) | Avg Latency={avg_ms:.0f}ms",
                    flush=True,
                )
        ckpt_f.close()

    if len(done_map) < len(cases):
        return None, list(done_map.values()), timed_out

    results = [done_map[c["case_id"]] for c in cases]
    total = len(results)
    sql_pass = sum(1 for r in results if r["ok"])
    num_pass = sum(1 for r in results if r["num_ok"])
    warn_total = sum(1 for r in results if r["req_warn"])
    warn_pass = sum(1 for r in results if r["req_warn"] and r["warn_ok"])
    refusal_total = sum(1 for r in results if r["is_unans"])
    refusal_pass = sum(1 for r in results if r["is_unans"] and r["refusal_ok"])
    overall_pass = sum(1 for r in results if r["all_ok"])
    live_calls = sum(1 for r in results if r["used_live_llm"])
    avg_latency_ms = round(sum(r["llm_latency_ms"] for r in results) / max(1, total), 1)

    cat_stats: dict[str, dict[str, int]] = {}
    sample_failures: list[dict] = []
    for r in results:
        cat = r["category"]
        cat_stats.setdefault(cat, {"total": 0, "passed": 0})
        cat_stats[cat]["total"] += 1
        if r["all_ok"]:
            cat_stats[cat]["passed"] += 1
        elif len(sample_failures) < 25:
            sample_failures.append({
                "case_id": r["case_id"],
                "category": cat,
                "question": r["question"],
                "ok": r["ok"],
                "num_ok": r["num_ok"],
                "warn_ok": r["warn_ok"],
                "sql": r["sql"][:200],
                "row_count": r["row_count"],
                "error": r["error"],
            })

    summary = {
        "mode": mode,
        "total_cases": total,
        "live_llm_verified_calls": live_calls,
        "avg_llm_latency_ms": avg_latency_ms,
        "sql_exec_pass": sql_pass,
        "sql_exec_rate": round(sql_pass * 100.0 / total, 2),
        "numeric_exact_pass": num_pass,
        "numeric_exact_rate": round(num_pass * 100.0 / total, 2),
        "caliber_guard_pass": warn_pass,
        "caliber_guard_total": warn_total,
        "caliber_guard_rate": round(warn_pass * 100.0 / max(1, warn_total), 2),
        "hallucination_guard_pass": refusal_pass,
        "hallucination_guard_total": refusal_total,
        "hallucination_guard_rate": round(refusal_pass * 100.0 / max(1, refusal_total), 2),
        "overall_pass": overall_pass,
        "overall_accuracy": round(overall_pass * 100.0 / total, 2),
        "category_breakdown": cat_stats,
        "sample_failures": sample_failures,
    }
    return summary, results, False


def store_governed_run(conn, summary, cases, executed_at):
    """Keep previous run artifacts and append an attributable, complete benchmark."""
    from scripts.strict_answers import VERSION
    providers = sorted({case["llm_backend"] for case in cases if case.get("used_live_llm")})
    summary = dict(summary, grading_version=VERSION, providers=providers)
    payload = {"executed_at": executed_at, "grading_version": VERSION,
               "enhanced_v2_summary": summary, "enhanced_v2_cases": cases}
    target = Path(LIVE_LOG_JSON)
    if target.exists():
        old = target.read_bytes()
        archive = target.parent / "evaluation_history"
        archive.mkdir(exist_ok=True)
        previous = archive / (hashlib.sha256(old).hexdigest()[:16] + ".json")
        if not previous.exists():
            previous.write_bytes(old)
    from tempfile import NamedTemporaryFile
    with NamedTemporaryFile("w",dir=target.parent,encoding="utf-8",delete=False) as stream:
        json.dump(payload,stream,ensure_ascii=False,indent=1)
    try:
        with conn:
            conn.execute("""INSERT INTO eval_runs(eval_run_id,executed_at,engine_mode,total_cases,
                        sql_exec_pass,numeric_exact_pass,caliber_guard_pass,hallucination_guard_pass,
                        overall_accuracy,report_json) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        ("LIVE-STRICT-"+uuid.uuid4().hex[:12],executed_at,"ENHANCED_V2_GOVERNED_STRICT",
                         summary["total_cases"],summary["sql_exec_pass"],summary["numeric_exact_pass"],
                         summary["caliber_guard_pass"],summary["hallucination_guard_pass"],
                         summary["overall_accuracy"],json.dumps(summary,ensure_ascii=False)))
        os.replace(stream.name,target)
    finally:
        Path(stream.name).unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--max-seconds", type=int, default=470)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--governed-only", action="store_true", help="只跑当前在线模型的完整400题，保留既有评测历史")
    args = parser.parse_args()

    if args.reset:
        for m in ("enhanced_v2", "baseline_v1"):
            if os.path.exists(_ckpt_path(m)):
                os.remove(_ckpt_path(m))

    t_global = time.time()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    all_cases = [dict(r) for r in conn.execute("SELECT * FROM golden_qa_cases ORDER BY case_id").fetchall()]

    # Run ALL 400 cases on Enhanced v2 (Governed Live LLM), and stratified 130 cases (10 per category) on Baseline v1 (Raw Schema Live LLM)
    by_cat: dict[str, list[dict]] = {}
    for c in all_cases:
        by_cat.setdefault(c["category"], []).append(c)
    v1_cases = []
    for cat in sorted(by_cat.keys()):
        v1_cases.extend(by_cat[cat][:5])

    v2, v2_details, v2_partial = evaluate_mode(all_cases, "enhanced_v2", workers=args.workers, max_seconds=args.max_seconds, t_global_start=t_global)
    if v2 is None or v2_partial:
        conn.close()
        print("[CHUNK_SAVED] Progress saved to checkpoint. Re-run command to continue next chunk.", flush=True)
        return

    if args.governed_only:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            store_governed_run(conn, v2, v2_details, now_iso)
        finally:
            conn.close()
        print(f"[OK] {v2['overall_pass']}/{v2['total_cases']}，完整结果已保存至 {LIVE_LOG_JSON}")
        return

    v1, v1_details, v1_partial = evaluate_mode(v1_cases, "baseline_v1", workers=args.workers, max_seconds=args.max_seconds, t_global_start=t_global)
    if v1 is None or v1_partial:
        conn.close()
        print("[CHUNK_SAVED] Enhanced v2 400/400 complete! Baseline v1 progress saved. Re-run command to finish Baseline v1.", flush=True)
        return

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(LIVE_LOG_JSON, "w", encoding="utf-8") as f:
        json.dump(
            {"executed_at": now_iso, "enhanced_v2_summary": v2, "baseline_v1_summary": v1, "enhanced_v2_cases": v2_details, "baseline_v1_cases": v1_details},
            f,
            ensure_ascii=False,
            indent=2,
        )

    with conn:
        for tag, rep in [("BASELINE_V1_RAW_SCHEMA", v1), ("ENHANCED_V2_GOVERNED", v2)]:
            run_id = f"LIVE-{tag[:8]}-{uuid.uuid4().hex[:6]}"
            conn.execute(
                """
                INSERT INTO eval_runs (
                    eval_run_id, executed_at, engine_mode, total_cases,
                    sql_exec_pass, numeric_exact_pass, caliber_guard_pass,
                    hallucination_guard_pass, overall_accuracy, report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    now_iso,
                    tag,
                    rep["total_cases"],
                    rep["sql_exec_pass"],
                    rep["numeric_exact_pass"],
                    rep["caliber_guard_pass"],
                    rep["hallucination_guard_pass"],
                    rep["overall_accuracy"],
                    json.dumps(rep, ensure_ascii=False),
                ),
            )
    conn.close()

    os.makedirs(os.path.dirname(REPORT_MD_PATH), exist_ok=True)
    md = [
        "# 400 题黄金问数集【100% 真实在线大模型】对照验证报告",
        "",
        f"- **评测完成时间**：`{now_iso}`",
        f"- **在线大模型调用核验**：Enhanced v2 真实在线调用 **{v2['live_llm_verified_calls']}/{v2['total_cases']} 次**（平均延迟 `{v2['avg_llm_latency_ms']} ms`），Baseline v1 真实在线调用 **{v1['live_llm_verified_calls']}/{v1['total_cases']} 次**（`allow_offline_fallback=False`，零离线规则替代）。",
        "- **完整逐题 SQL 与延迟审计日志**：已落盘保存至 `data/live_llm_eval_details.json`。",
        "",
        "## 一、 真实在线大模型 A/B 对照实验结果（同一在线模型：无治理层 vs 有数据治理层）",
        "",
        "| 评估维度 | Baseline v1（配置的在线模型 + 仅原始表结构） | Enhanced v2（配置的在线模型 + 语义治理层 + SQL自愈） | 治理增益 (Δ) |",
        "|---|---|---|---|",
        f"| **SQL 生成与执行通过率** | {v1['sql_exec_pass']}/{v1['total_cases']} ({v1['sql_exec_rate']}%) | **{v2['sql_exec_pass']}/{v2['total_cases']} ({v2['sql_exec_rate']}%)** | **+{v2['sql_exec_rate'] - v1['sql_exec_rate']:.2f} pct** |",
        f"| **完整结果匹配率** | {v1['numeric_exact_pass']}/{v1['total_cases']} ({v1['numeric_exact_rate']}%) | **{v2['numeric_exact_pass']}/{v2['total_cases']} ({v2['numeric_exact_rate']}%)** | **+{v2['numeric_exact_rate'] - v1['numeric_exact_rate']:.2f} pct** |",
        f"| **跨源/不可比口径提示召回率** | {v1['caliber_guard_pass']}/{v1['caliber_guard_total']} ({v1['caliber_guard_rate']}%) | **{v2['caliber_guard_pass']}/{v2['caliber_guard_total']} ({v2['caliber_guard_rate']}%)** | **+{v2['caliber_guard_rate'] - v1['caliber_guard_rate']:.2f} pct** |",
        f"| **未收录主体与预测合规拒答率** | {v1['hallucination_guard_pass']}/{v1['hallucination_guard_total']} ({v1['hallucination_guard_rate']}%) | **{v2['hallucination_guard_pass']}/{v2['hallucination_guard_total']} ({v2['hallucination_guard_rate']}%)** | **+{v2['hallucination_guard_rate'] - v1['hallucination_guard_rate']:.2f} pct** |",
        f"| **端到端综合通过率** | {v1['overall_pass']}/{v1['total_cases']} ({v1['overall_accuracy']}%) | **{v2['overall_pass']}/{v2['total_cases']} ({v2['overall_accuracy']}%)** | **+{v2['overall_accuracy'] - v1['overall_accuracy']:.2f} pct** |",
        "",
        "## 二、 分场景（13大类）真实在线大模型表现明细",
        "",
        "| 测试场景类别 | 题数 | Baseline v1 (裸表 LLM) | Enhanced v2 (治理增强 LLM) |",
        "|---|---|---|---|",
    ]
    for cat in sorted(v2["category_breakdown"].keys()):
        t2 = v2["category_breakdown"][cat]["total"]
        p2 = v2["category_breakdown"][cat]["passed"]
        t1 = v1["category_breakdown"].get(cat, {}).get("total", 1)
        p1 = v1["category_breakdown"].get(cat, {}).get("passed", 0)
        md.append(f"| `{cat}` | {t2} | {p1}/{t1} ({p1*100/t1:.1f}%) | **{p2}/{t2} ({p2*100/t2:.1f}%)** |")

    with open(REPORT_MD_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    print(f"\n[DONE] 100% LIVE LLM Benchmark Finished! Baseline v1={v1['overall_accuracy']}% -> Enhanced v2={v2['overall_accuracy']}%", flush=True)
    if v2["sample_failures"]:
        print("Enhanced v2 sample failures:", json.dumps(v2["sample_failures"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
