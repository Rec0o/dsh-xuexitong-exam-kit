"""Self-contained benchmark: DOM-first CDP quiz loop vs screenshot-driven UI steps.

Creates a synthetic 85-question 学习通-like page (same class names: .questionLi,
.answerBg, .num_option, .answer_p, .nextDiv a, getTheNextQuestion), starts a
separate headless Edge profile with a devtools port, then measures:
  * one-shot DOM extraction of 85 questions (full-page copy)
  * batch fill of 85 questions: real CDP mouse events on option + next, waiting
    for the question DOM to actually change each time
  * a screenshot roundtrip for reference
Nothing touches the user's Edge profile, cookies, or real exam data.
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cdp import CDP, CDPError, connect_page, http_json  # noqa: E402
from fast_quiz import EXTRACT_JS, extract, fill_answers  # noqa: E402

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 9333


def synthetic_questions(n=85):
    qs = []
    for i in range(1, n + 1):
        a, b = i + 2, i * 2 + 1
        correct = a + b
        opts = [str(correct), str(correct + 1), str(correct - 1), str(correct + 3)]
        # rotate correct position deterministically
        k = i % 4
        opts = opts[-k:] + opts[:-k] if k else opts
        qs.append({"id": f"syn{i:03d}", "type": "单选题",
                   "stem": f"第{i}题：计算 {a} + {b} 等于多少？", "options": opts})
    return qs


def single_html(qs, delay_ms=0):
    data = json.dumps(qs, ensure_ascii=False)
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>模拟考试（本地基准）</title>
<style>
body{{font-family:"Microsoft YaHei",sans-serif;margin:0;background:#f3f4f6;color:#222}}
#app{{max-width:820px;margin:24px auto;background:#fff;padding:24px 32px;border-radius:10px;min-height:460px;box-sizing:border-box}}
.mark_name{{font-size:18px;line-height:1.6;margin:0 0 18px;font-weight:600}}
.answerBg{{display:flex;gap:12px;align-items:flex-start;border:1px solid #dcdfe6;border-radius:8px;padding:12px 14px;margin:10px 0;cursor:pointer}}
.answerBg:hover{{border-color:#409eff}}
.answerBg.check_answer{{border-color:#409eff;background:#ecf5ff}}
.num_option{{font-weight:700;color:#409eff;min-width:18px}}
.nextDiv{{max-width:820px;margin:0 auto;padding:0 32px 28px;text-align:right}}
.nextDiv a{{display:inline-block;background:#409eff;color:#fff;border-radius:6px;padding:10px 26px;text-decoration:none;cursor:pointer}}
.done{{font-size:22px;text-align:center;padding:120px 0;color:#2e8b57}}
</style></head><body>
<div id="app"></div>
<div class="nextDiv"><a href="javascript:void(0)" onclick="getTheNextQuestion(1)">下一题</a></div>
<script>
const Q = {data};
let idx = 0; const answers = {{}}; let busy = false;
window.DELAY_MS = {delay_ms};
function render() {{
  const app = document.getElementById('app');
  if (idx >= Q.length) {{ app.innerHTML = '<div class="done">已完成，共 ' + Q.length + ' 题</div>'; return; }}
  const q = Q[idx];
  app.innerHTML = '<div class="questionLi" data="' + q.id + '"><h3 class="mark_name colorDeep">'
    + (idx + 1) + '. (' + q.type + ', 1.0 分) ' + q.stem + '</h3><div class="stem_answer">'
    + q.options.map((t, i) => '<div class="answerBg" role="radio" onclick="saveSingleSelect(this,\\'' + q.id + '\\')">'
      + '<span class="num_option">' + 'ABCD'[i] + '</span><div class="answer_p">' + t + '</div></div>').join('')
    + '</div></div>';
}}
function saveSingleSelect(el, id) {{
  [...el.parentNode.querySelectorAll('.answerBg')].forEach(x => x.classList.remove('check_answer'));
  el.classList.add('check_answer');
  answers[id] = el.querySelector('.num_option').textContent.trim();
}}
function getTheNextQuestion(step) {{
  if (busy) return; busy = true;
  setTimeout(() => {{ idx += step; render(); busy = false; }}, window.DELAY_MS);
}}
render();
</script></body></html>"""


def all_html(qs):
    blocks = []
    for i, q in enumerate(qs, 1):
        opts = "".join(
            f'<div class="answerBg"><span class="num_option">{"ABCD"[j]}</span><div class="answer_p">{t}</div></div>'
            for j, t in enumerate(q["options"]))
        blocks.append(f'<div class="questionLi" data="{q["id"]}"><h3 class="mark_name colorDeep">{i}. ({q["type"]}, 1.0 分) {q["stem"]}</h3><div class="stem_answer">{opts}</div></div>')
    return "<!doctype html><html><head><meta charset='utf-8'><title>模拟试卷总览</title></head><body>" + "".join(blocks) + "</body></html>"


def wait_port(port, timeout=12.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            http_json(port, "/json/version", timeout=1.0)
            return True
        except Exception:
            time.sleep(0.15)
    return False


def main():
    demo_dir = HERE / "demo"
    results_dir = HERE / "results"
    demo_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    qs = synthetic_questions(85)
    single = demo_dir / "single.html"
    allf = demo_dir / "all.html"
    single.write_text(single_html(qs, delay_ms=0), encoding="utf-8")
    allf.write_text(all_html(qs), encoding="utf-8")
    profile = Path(tempfile.gettempdir()) / "fast-cdp-bench-profile"
    shutil.rmtree(profile, ignore_errors=True)
    args = [EDGE, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check", "--disable-gpu", "--disable-extensions",
            "--window-size=1280,900", "--remote-allow-origins=*", single.as_uri()]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out = {}
    try:
        if not wait_port(PORT):
            raise SystemExit("Edge devtools port did not open")
        time.sleep(0.4)
        tabs = [t for t in http_json(PORT, "/json/list") if t.get("type") == "page"]
        target = next((t for t in tabs if "single.html" in t.get("url", "")), tabs[0])
        cdp = CDP(target["webSocketDebuggerUrl"])
        cdp.call("Runtime.enable")
        cdp.call("Page.enable")
        # wait for page ready
        for _ in range(60):
            if cdp.evaluate("document.querySelectorAll('.questionLi').length") == 1:
                break
            time.sleep(0.1)
        # 1) one DOM extraction of current question
        t = time.perf_counter(); info = extract(cdp); single_extract_ms = (time.perf_counter() - t) * 1000
        assert info["count"] == 1 and info["questions"][0]["options"][0]["label"] == "A"
        # 2) one screenshot roundtrip
        t = time.perf_counter(); png = cdp.screenshot(full=False); shot_ms = (time.perf_counter() - t) * 1000
        out["screenshot_bytes"] = len(png)
        # 3) batch fill 85 questions with real CDP mouse events
        answers = [("ABCD"[i % 4]) for i in range(85)]
        fill_res = fill_answers(cdp, answers, next_selector=".nextDiv a", settle_ms=20, poll_ms=10, verbose=False)
        # verify every saved answer and the end state
        end_state = cdp.evaluate("document.getElementById('app').innerText.trim()")
        saved = json.loads(cdp.evaluate("JSON.stringify(answers)"))
        mismatches = [i + 1 for i, a in enumerate(answers) if saved.get(qs[i]["id"]) != a]
        # 4) full-page extraction
        cdp.call("Page.navigate", {"url": allf.as_uri()})
        for _ in range(80):
            if cdp.evaluate("document.querySelectorAll('.questionLi').length") == 85:
                break
            time.sleep(0.05)
        t = time.perf_counter(); all_info = extract(cdp); all_extract_ms = (time.perf_counter() - t) * 1000
        cdp.close()
        times = [r["total_ms"] for r in fill_res["rows"]]
        out.update({
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "n_questions": 85,
            "byte_identical_semantics": "synthetic local page; selectors validated against a local real-page DOM sample (.questionLi/.answerBg/.num_option/.answer_p)",
            "single_question_extract_ms_incl_cdp": round(single_extract_ms, 2),
            "full_85_questions_extract_ms_incl_cdp": round(all_extract_ms, 1),
            "screenshot_roundtrip_ms": round(shot_ms, 1),
            "fill_total_s": fill_res["total_seconds"],
            "fill_avg_ms_per_q": fill_res["avg_ms_per_question"],
            "fill_p50_ms": round(statistics.median(times), 1),
            "fill_p95_ms": round(sorted(times)[int(0.95 * len(times)) - 1], 1),
            "fill_max_ms": round(max(times), 1),
            "end_state": end_state,
            "saved_answer_count": len(saved),
            "answer_mismatches": mismatches,
            "notes": "Each fill row = extract state + real mousePressed/mouseReleased on option + real click on next + poll until DOM question changes. Delay_MS=0; real server/fetch latency should be added per transition.",
            "fill_rows_sample": fill_res["rows"][:3],
        })
        res_path = results_dir / "benchmark.json"
        res_path.write_text(json.dumps({**out, "all_rows": fill_res["rows"]}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    main()
