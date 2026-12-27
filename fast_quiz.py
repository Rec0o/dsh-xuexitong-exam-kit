"""DOM-first quiz helper for 学习通-style pages, driven by CDP (no screenshots/OCR).

Typical fast run (after Edge was started with --remote-debugging-port=9333):
  python fast_quiz.py extract --port 9333 --out questions.json
  python fast_quiz.py fill --port 9333 --answers answers.json --next ".nextDiv a"

The model only solves questions (ideally in one batch). Recognition and clicking
are done here: one Runtime.evaluate reads the DOM, and Input.dispatchMouseEvent
produces real trusted mouse input for every option / next button.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cdp import CDP, CDPError, connect_page, list_tabs  # noqa: E402

EXTRACT_JS = r"""
(() => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const qs = [...document.querySelectorAll('.questionLi')];
  const out = qs.map((q, idx) => {
    const hint = q.querySelector('input[name^="typeName"]')?.value || '';
    const aria = q.querySelector('.mark_name [aria-label]')?.getAttribute('aria-label') || '';
    const type = hint || (aria.match(/[(（]([^,，]+)/) || [])[1] || '';
    const fullName = norm(q.querySelector('.mark_name')?.innerText || '');
    let stem = fullName.replace(/^\d+\s*[\.、．]\s*[\(（][^\)）]*[\)）]\s*/, '').replace(/^\s*标记\s*/, '');
    if (!stem) stem = norm(q.querySelector('.mark_name')?.textContent || '');
    const opts = [...q.querySelectorAll('.answerBg')].map(o => ({
      label: norm(o.querySelector('.num_option, .num_option_dx')?.textContent || ''),
      text: norm(o.querySelector('.answer_p')?.innerText || ''),
    }));
    return {
      n: idx + 1,
      id: q.getAttribute('data') || '',
      type,
      stem,
      options: opts,
      full_name: fullName,
    };
  });
  return { url: location.href, title: document.title, count: qs.length, questions: out };
})()
"""

STATE_JS = r"""
(() => {
  const q = document.querySelector('.questionLi');
  return {
    id: q ? (q.getAttribute('data') || '') : null,
    text: q ? (q.innerText || '').replace(/\s+/g, ' ').slice(0, 160) : null,
    url: location.href,
    title: document.title,
  };
})()
"""

LOCATE_OPTION_JS = r"""
(function(label) {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const q = document.querySelector('.questionLi');
  if (!q) return { err: 'no questionLi on page' };
  const opts = [...q.querySelectorAll('.answerBg')];
  let el = opts.find(o => norm(o.querySelector('.num_option, .num_option_dx')?.textContent || '') === label);
  if (!el) el = opts.find(o => (o.querySelector('.num_option, .num_option_dx')?.textContent || '').trim().toUpperCase() === label);
  if (!el) return { err: 'option label not found: ' + label, labels: opts.map(o => norm(o.querySelector('.num_option, .num_option_dx')?.textContent || '')) };
  el.scrollIntoView({ block: 'center', inline: 'nearest' });
  const r = el.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height };
})(%s)
"""

LOCATE_SELECTOR_JS = r"""
(function(sel) {
  const els = [...document.querySelectorAll(sel)];
  const el = els.find(e => {
    const r = e.getBoundingClientRect();
    const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  }) || els[0];
  if (!el) return { err: 'selector not found: ' + sel, count: els.length };
  el.scrollIntoView({ block: 'center', inline: 'nearest' });
  const r = el.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height, text: (el.innerText || '').trim().slice(0, 40) };
})(%s)
"""


def extract(cdp: CDP) -> dict:
    return cdp.evaluate(EXTRACT_JS)


def locate(cdp: CDP, js_template: str, arg: str) -> dict:
    return cdp.evaluate(js_template % json.dumps(arg, ensure_ascii=False))


def click_found(cdp: CDP, loc: dict):
    if not loc or loc.get("err"):
        raise CDPError("locate failed: " + json.dumps(loc, ensure_ascii=False))
    cdp.mouse_click(loc["x"], loc["y"])
    return loc


def fill_answers(
    cdp: CDP,
    answers: list[str],
    next_selector: str = ".nextDiv a",
    advance_last: bool = False,
    settle_ms: int = 25,
    wait_timeout: float = 6.0,
    poll_ms: int = 15,
    verbose: bool = False,
) -> dict:
    """answers[i] is the label(s) for the i-th presented question, e.g. 'A' or 'ABD'."""
    rows = []
    t_all = time.perf_counter()
    n = len(answers)
    for i, ans in enumerate(answers):
        t0 = time.perf_counter()
        state0 = cdp.evaluate(STATE_JS)
        info = extract(cdp)
        if info.get("count") != 1:
            raise CDPError(f"expected exactly 1 .questionLi on live page, got {info.get('count')} (at answer {i + 1})")
        q = info["questions"][0]
        labels = [c.upper() for c in str(ans) if not c.isspace()]
        clicked = []
        for lab in labels:
            t_opt = time.perf_counter()
            loc = locate(cdp, LOCATE_OPTION_JS, lab)
            click_found(cdp, loc)
            clicked.append({"label": lab, "locate_click_ms": round((time.perf_counter() - t_opt) * 1000, 1),
                            "xy": [round(loc["x"], 1), round(loc["y"], 1)]})
            time.sleep(settle_ms / 1000)
        t_next = time.perf_counter()
        transition_ms = 0.0
        if i < n - 1 or advance_last:
            loc = locate(cdp, LOCATE_SELECTOR_JS, next_selector)
            click_found(cdp, loc)
            deadline = time.perf_counter() + wait_timeout
            changed = False
            while time.perf_counter() < deadline:
                time.sleep(poll_ms / 1000)
                st = cdp.evaluate(STATE_JS)
                if st.get("id") != state0.get("id") or st.get("text") != state0.get("text") or st.get("url") != state0.get("url"):
                    changed = True
                    break
            transition_ms = (time.perf_counter() - t_next) * 1000
            if not changed:
                raise CDPError(f"next transition did not happen after answer {i + 1} (stuck at id={state0.get('id')})")
            if i < n - 1:
                t_unused = 0
        total_ms = (time.perf_counter() - t0) * 1000
        row = {"i": i + 1, "qid": q.get("id"), "answer": "".join(labels), "clicked": clicked,
               "next_click_plus_wait_ms": round(transition_ms, 1), "total_ms": round(total_ms, 1)}
        rows.append(row)
        if verbose:
            print(f"[{i + 1}/{n}] {ans} qid={q.get('id')} {total_ms:.0f}ms")
    return {"count": n, "answers": answers, "total_seconds": round(time.perf_counter() - t_all, 3),
            "avg_ms_per_question": round(sum(r["total_ms"] for r in rows) / max(1, n), 1), "rows": rows}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract")
    e.add_argument("--port", type=int, default=9333)
    e.add_argument("--url-contains", default=None)
    e.add_argument("--out", default=None)
    f = sub.add_parser("fill")
    f.add_argument("--port", type=int, default=9333)
    f.add_argument("--url-contains", default=None)
    f.add_argument("--answers", required=True, help="JSON: list of label strings, or {questionId: labels}")
    f.add_argument("--next", default=".nextDiv a")
    f.add_argument("--advance-last", action="store_true")
    f.add_argument("--settle-ms", type=int, default=25)
    f.add_argument("--verbose", action="store_true")
    t = sub.add_parser("tabs")
    t.add_argument("--port", type=int, default=9333)
    a = ap.parse_args()
    if a.cmd == "tabs":
        for x in list_tabs(a.port):
            print(x.get("id"), x.get("title"), x.get("url"))
        return
    cdp = connect_page(a.port, getattr(a, "url_contains", None))
    try:
        if a.cmd == "extract":
            data = extract(cdp)
            text = json.dumps(data, ensure_ascii=False, indent=2)
            if a.out:
                Path(a.out).write_text(text, encoding="utf-8")
                print(f"wrote {a.out}: {data['count']} question(s) from {data['url']}")
            else:
                print(text)
        elif a.cmd == "fill":
            raw = json.loads(Path(a.answers).read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                info = extract(cdp)
                if "questions" not in raw and "answers" in raw:
                    raw = raw["answers"]
                if isinstance(raw, dict):
                    # questionId -> labels
                    seq = [raw.get(q.get("id"), "") for q in info["questions"]]
                    if any(not s for s in seq) and info["count"] == 1:
                        raise CDPError("answers is a dict but current single question id has no entry")
                    raw = seq
            res = fill_answers(cdp, raw, next_selector=a.next, advance_last=a.advance_last,
                               settle_ms=a.settle_ms, verbose=a.verbose)
            print(json.dumps({k: res[k] for k in ("count", "total_seconds", "avg_ms_per_question")}, ensure_ascii=False))
            if a.verbose:
                out = Path(a.answers).with_suffix(".result.json")
                out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
                print("detail ->", out)
    finally:
        cdp.close()


if __name__ == "__main__":
    main()
