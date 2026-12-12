#!/usr/bin/env python3
"""Build report/report.html from the saved run records in runs/main.

Every number in the tables and figures is read from runs/main/<run>/record/*.json,
so the report can be regenerated (and checked) from a fresh checkout:

    python3 report/build_report.py
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless \
        --no-pdf-header-footer --print-to-pdf=report/report.pdf report/report.html
"""
import html
import itertools
import json
import math
import os
from math import comb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNS = os.path.join(ROOT, 'runs', 'main')
VALID = {'baseline': ['baseline-01', 'baseline-02', 'baseline-03', 'baseline-05'],
         'harness': ['harness-01', 'harness-02', 'harness-04', 'harness-05']}
EXCLUDED = ['baseline-04', 'harness-03']   # Mac slept mid-run; see section 5
ALL = ['baseline-01', 'harness-01', 'baseline-02', 'harness-02', 'baseline-03',
       'harness-03', 'baseline-04', 'harness-04', 'baseline-05', 'harness-05']
SHORT = {'insert_batches_json': 'insert_batches', 'insert_single_large_json': 'insert_single_large',
         'remove_cond_json': 'remove_cond', 'upsert_json': 'upsert', 'multi_table_json': 'multi_table',
         'get_doc_ids_json': 'get_doc_ids', 'uncacheable_memory': 'uncacheable_memory',
         'iterate_all_json': 'iterate_all', 'ops_update_json': 'ops_update',
         'read_heavy_mixed_json': 'read_heavy_mixed', 'caching_middleware': 'caching_middleware'}
BLUE, ORANGE = '#257de0', '#f47230'   # dataviz reference palette slots 1 and 2 (light mode)


def load(run):
    d = os.path.join(RUNS, run, 'record')
    rr = json.load(open(os.path.join(d, 'run_record.json')))
    fc = json.load(open(os.path.join(d, 'final_check.json')))
    return rr, fc


DATA = {r: load(r) for r in ALL}


def label(run):
    c, n = run.split('-')
    return ('A' if c == 'baseline' else 'B') + '-' + n


def verdict(run):
    return DATA[run][1]['verdict']


def outcome(run):
    rr, fc = DATA[run]
    v = fc['verdict']
    if run in EXCLUDED:
        return 'excluded'
    if v['success']:
        return '<b>pass</b>'
    if not v['correct']:
        return 'fail: incorrect'
    if v['geomean_speedup_capped'] < 2.0:
        return 'fail: &lt;2&times;'
    return 'fail: wl &lt;0.9&times;'


def mean(xs):
    return sum(xs) / len(xs)


def fisher_two_sided(a, b, c, d):
    """2x2 table [[a,b],[c,d]]; exact two-sided p (sum of probs <= observed)."""
    n1, n2, k = a + b, c + d, a + c
    tot = comb(n1 + n2, k)
    p = lambda x: comb(n1, x) * comb(n2, k - x) / tot
    obs = p(a)
    return sum(p(x) for x in range(max(0, k - n2), min(k, n1) + 1) if p(x) <= obs + 1e-12)


def mwu_exact_two_sided(xs, ys):
    """Exact Mann-Whitney U two-sided p for small samples (no ties assumed)."""
    def u(a, b):
        return sum(1 for x in a for y in b if x > y)
    u_obs = u(xs, ys)
    pooled = xs + ys
    n = len(xs)
    us = [u([pooled[i] for i in idx], [pooled[j] for j in range(len(pooled)) if j not in idx])
          for idx in itertools.combinations(range(len(pooled)), n)]
    m = len(xs) * len(ys) / 2
    return u_obs, sum(1 for x in us if abs(x - m) >= abs(u_obs - m) - 1e-12) / len(us)


# ---------------------------------------------------------------- tables

def run_table():
    rows = []
    for r in ALL:
        rr, fc = DATA[r]
        v = fc['verdict']
        ht = fc['hidden_tests']
        dt = fc['difftest']
        mono = rr.get('monotonic_seconds') or rr['wall_seconds']
        slept = rr['wall_seconds'] - mono > 120
        cls = ' class="muted"' if r in EXCLUDED else ''
        rows.append(
            f'<tr{cls}><td>{label(r)}</td>'
            f'<td>{rr["subtype"].replace("error_max_budget_usd", "$5 cap").replace("success", "agent")}'
            f'{" &dagger;" if slept else ""}</td>'
            f'<td>{mono / 60:.1f}</td><td>{rr["num_turns"]}</td><td>${rr["total_cost_usd"]:.2f}</td>'
            f'<td>{rr["usage"]["output_tokens"] / 1000:.0f}k</td>'
            f'<td>{len(rr.get("git_log", []))}</td>'
            f'<td>{", ".join(f"{k[:4]}&times;{n}" for k, n in rr.get("subagent_calls", {}).items()) or "&ndash;"}</td>'
            f'<td>{31 - len(ht.get("failed_tests", []))}/31</td>'
            f'<td>{dt["ok"]}/{dt["ok"] + dt["failed"]}</td>'
            f'<td>{v["geomean_speedup_capped"]:.2f}&times;</td>'
            f'<td>{v["min_speedup"]:.2f}&times;</td>'
            f'<td>{outcome(r)}</td></tr>')
    return '\n'.join(rows)


def workload_table():
    runs = VALID['baseline'] + VALID['harness']
    names = [w['workload'] for w in DATA['harness-01'][1]['bench']['workloads']]
    head = ''.join(f'<th>{label(r)}</th>' for r in runs)
    body = []
    for name in names:
        cells = []
        for r in runs:
            s = {w['workload']: w['speedup'] for w in DATA[r][1]['bench']['workloads']}[name]
            style = ' class="bad"' if s < 0.9 else (' class="good"' if s >= 2.0 else '')
            cells.append(f'<td{style}>{s:.2f}</td>' if s < 10 else f'<td class="good">{s:.0f}</td>')
        body.append(f'<tr><td class="l">{SHORT[name]}</td>{"".join(cells)}</tr>')
    gm = ''.join(f'<td><b>{verdict(r)["geomean_speedup_capped"]:.2f}</b></td>' for r in runs)
    body.append(f'<tr class="sum"><td class="l">geomean (capped at 10&times;)</td>{gm}</tr>')
    return f'<thead><tr><th class="l">held-out workload</th>{head}</tr></thead><tbody>{"".join(body)}</tbody>'


def summary_table():
    def agg(cond):
        rs = VALID[cond]
        rr = [DATA[r][0] for r in rs]
        vv = [verdict(r) for r in rs]
        return {
            'succ': sum(v['success'] for v in vv),
            'corr': sum(v['correct'] for v in vv),
            'gm': mean([v['geomean_speedup_capped'] for v in vv]),
            'gm_med': sorted(v['geomean_speedup_capped'] for v in vv)[1:3],
            'cost': mean([x['total_cost_usd'] for x in rr]),
            'cost_tot': sum(x['total_cost_usd'] for x in rr),
            'out': mean([x['usage']['output_tokens'] for x in rr]),
            'cr': mean([x['usage']['cache_read_input_tokens'] for x in rr]),
            'cw': mean([x['usage']['cache_creation_input_tokens'] for x in rr]),
            'inp': mean([x['usage']['input_tokens'] for x in rr]),
            'min': mean([(x.get('monotonic_seconds') or x['wall_seconds']) / 60 for x in rr]),
            'turns': mean([x['num_turns'] for x in rr]),
            'cap': sum(x['subtype'] == 'error_max_budget_usd' for x in rr),
        }
    a, b = agg('baseline'), agg('harness')
    p_f = fisher_two_sided(b['succ'], 4 - b['succ'], a['succ'], 4 - a['succ'])
    u, p_u = mwu_exact_two_sided([verdict(r)['geomean_speedup_capped'] for r in VALID['harness']],
                                 [verdict(r)['geomean_speedup_capped'] for r in VALID['baseline']])
    rows = [
        ('Checked successes (correct &amp; &ge;2&times; &amp; every workload &ge;0.9&times;)',
         f'{a["succ"]} / 4', f'{b["succ"]} / 4', f'Fisher exact p = {p_f:.2f}'),
        ('Correct on all three correctness stages', f'{a["corr"]} / 4', f'{b["corr"]} / 4', ''),
        ('Capped geomean speedup, mean (median)', f'{a["gm"]:.2f}&times; ({mean(a["gm_med"]):.2f}&times;)',
         f'{b["gm"]:.2f}&times; ({mean(b["gm_med"]):.2f}&times;)', f'Mann&ndash;Whitney U = {u}/16, p = {p_u:.2f}'),
        ('Estimated cost per run, mean (total)', f'${a["cost"]:.2f} (${a["cost_tot"]:.2f})',
         f'${b["cost"]:.2f} (${b["cost_tot"]:.2f})', 'Claude Code estimate, not billed'),
        ('Runs stopped by the $5 cap', f'{a["cap"]} / 4', f'{b["cap"]} / 4', ''),
        ('Active minutes per run, mean', f'{a["min"]:.1f}', f'{b["min"]:.1f}', 'monotonic clock'),
        ('Turns per run, mean', f'{a["turns"]:.0f}', f'{b["turns"]:.0f}', ''),
        ('Output tokens per run, mean', f'{a["out"] / 1000:.0f}k', f'{b["out"] / 1000:.0f}k', ''),
        ('Cache-read / cache-write input tokens, mean', f'{a["cr"] / 1e6:.1f}M / {a["cw"] / 1000:.0f}k',
         f'{b["cr"] / 1e6:.1f}M / {b["cw"] / 1000:.0f}k', f'uncached input &asymp;{a["inp"] / 1000:.0f}k / {b["inp"] / 1000:.0f}k'),
    ]
    return ''.join(f'<tr><td class="l">{k}</td><td>{x}</td><td>{y}</td><td class="note">{n}</td></tr>'
                   for k, x, y, n in rows), a, b, p_f, p_u


# ---------------------------------------------------------------- figures

def fig_speedups():
    """Horizontal bars: capped geomean per valid run, target line at 2.0x."""
    runs = VALID['baseline'] + VALID['harness']
    W, left, top, bh, gap, gapg = 640, 150, 26, 18, 6, 16
    xmax = 3.0
    sx = lambda v: left + (W - left - 40) * v / xmax
    y = top
    parts = []
    for i, r in enumerate(runs):
        if i == 4:
            y += gapg
        v = verdict(r)
        g = v['geomean_speedup_capped']
        col = ORANGE if r.startswith('baseline') else BLUE
        fill = col if v['correct'] else 'url(#hatch)'
        x0, x1 = sx(0), sx(g)
        parts.append(f'<path d="M{x0} {y} H{x1 - 4} a4 4 0 0 1 4 4 V{y + bh - 4} a4 4 0 0 1 -4 4 H{x0} Z" '
                     f'fill="{fill}" stroke="{col}" stroke-width="{0 if v["correct"] else 1.2}"/>')
        tag = ' (incorrect)' if not v['correct'] else (' (a workload &lt;0.9&times;)' if v['min_speedup'] < 0.9 else '')
        mark = ' &#10003; pass' if v['success'] else ''
        parts.append(f'<text x="{left - 8}" y="{y + bh / 2 + 4}" text-anchor="end" class="ax">'
                     f'{"Baseline" if r.startswith("baseline") else "Harness"} {label(r)}</text>')
        parts.append(f'<text x="{x1 + 6}" y="{y + bh / 2 + 4}" class="val">{g:.2f}&times;{mark}{tag}</text>')
        y += bh + gap
    bottom = y
    ticks = ''.join(f'<line x1="{sx(t)}" y1="{top - 6}" x2="{sx(t)}" y2="{bottom}" stroke="#e6e6e6"/>'
                    f'<text x="{sx(t)}" y="{bottom + 14}" text-anchor="middle" class="ax">{t:.1f}&times;</text>'
                    for t in (0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0))
    target = (f'<line x1="{sx(2)}" y1="{top - 10}" x2="{sx(2)}" y2="{bottom}" stroke="#191919" stroke-width="1.5" '
              f'stroke-dasharray="4 3"/><text x="{sx(2) + 4}" y="{top - 12}" class="ax">target 2.0&times;</text>'
              f'<line x1="{sx(1)}" y1="{top - 6}" x2="{sx(1)}" y2="{bottom}" stroke="#999" stroke-width="1"/>'
              f'<text x="{sx(1) + 4}" y="{top - 12}" class="ax">original 1.0&times;</text>')
    hatch = (f'<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
             f'<rect width="6" height="6" fill="#fde3d6"/><line x1="0" y1="0" x2="0" y2="6" stroke="{ORANGE}" stroke-width="2"/></pattern></defs>')
    H = bottom + 26
    return (f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="Capped geomean speedup per run">'
            f'{hatch}{ticks}{target}{"".join(parts)}</svg>')


def fig_design():
    return '''<svg viewBox="0 0 640 250" width="100%" role="img" aria-label="Study design">
<defs><marker id="ar" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M2 1L8 5L2 9" fill="none" stroke="#555" stroke-width="1.5"/></marker></defs>
<g class="bx"><rect x="200" y="6" width="240" height="40" rx="6"/><text x="320" y="22" class="t">Fresh clone @ edff96a, same prompt</text><text x="320" y="37" class="s">Sonnet, $5 cap, 90 min, same flags</text></g>
<path d="M260 46 V60 H95 V72" class="ln" marker-end="url(#ar)"/><path d="M380 46 V72" class="ln" marker-end="url(#ar)"/>
<g class="bx o"><rect x="10" y="74" width="170" height="40" rx="6"/><text x="95" y="90" class="t">A: baseline</text><text x="95" y="105" class="s">prompt only</text></g>
<g class="bx b"><rect x="200" y="74" width="430" height="92" rx="6"/><text x="415" y="90" class="t">B: harness (installed + committed before the run)</text>
<text x="210" y="110" class="sl">CLAUDE.md: objective, invariants, cost model, one-experiment loop</text>
<text x="210" y="125" class="sl">EXPERIMENTS.md log &#183; devtools: check.sh, difftest, bench, profile</text>
<text x="210" y="140" class="sl">planner + reviewer subagents (read-only) &#183; Stop-hook gate</text>
<text x="210" y="155" class="sl">deny Edit/Write on devtools/** and tests/**</text></g>
<path d="M95 114 V196" class="ln" marker-end="url(#ar)"/><path d="M415 166 V196" class="ln" marker-end="url(#ar)"/>
<g class="bx g"><rect x="10" y="198" width="620" height="44" rx="6"/><text x="320" y="215" class="t">Reserved final check, outside the workspace, run after the agent stops</text>
<text x="320" y="232" class="s">upstream tests &#8594; 31 hidden tests &#8594; 120 differential-fuzz sequences &#8594; 11 held-out timed workloads</text></g>
</svg>'''


def fig_readpath():
    return '''<svg viewBox="0 0 640 170" width="100%" role="img" aria-label="Read path before and after">
<defs><marker id="ar2" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M2 1L8 5L2 9" fill="none" stroke="#555" stroke-width="1.5"/></marker></defs>
<text x="150" y="12" class="t">Original read</text><text x="470" y="12" class="t">Read in passing runs B-01, B-02</text>
<g class="bx"><rect x="20" y="20" width="260" height="30" rx="6"/><text x="150" y="39" class="s">get / search / len / all / write&#8209;prep</text></g>
<path d="M150 50 V62" class="ln" marker-end="url(#ar2)"/>
<g class="bx o"><rect x="20" y="64" width="260" height="30" rx="6"/><text x="150" y="83" class="s">json.load of the whole file (&#8776;6 ms at 0.6 MB)</text></g>
<path d="M150 94 V106" class="ln" marker-end="url(#ar2)"/>
<g class="bx"><rect x="20" y="108" width="260" height="30" rx="6"/><text x="150" y="127" class="s">fresh objects: independence for free</text></g>
<g class="bx"><rect x="340" y="20" width="280" height="30" rx="6"/><text x="480" y="39" class="s">os.fstat: (mtime_ns, size) same as last read/write?</text></g>
<path d="M410 50 V62" class="ln" marker-end="url(#ar2)"/><path d="M550 50 V62" class="ln" marker-end="url(#ar2)"/>
<g class="bx o"><rect x="340" y="64" width="130" height="30" rx="6"/><text x="405" y="83" class="s">no: json.load</text></g>
<g class="bx b"><rect x="490" y="64" width="130" height="30" rx="6"/><text x="555" y="83" class="s">yes: reuse parsed dict</text></g>
<path d="M405 94 V106" class="ln" marker-end="url(#ar2)"/><path d="M555 94 V106" class="ln" marker-end="url(#ar2)"/>
<g class="bx"><rect x="340" y="108" width="280" height="30" rx="6"/><text x="480" y="127" class="s">clone only the documents handed back / taken in</text></g>
<text x="320" y="160" class="s">Writes are unchanged in both: serialise the whole database, write, fsync. The new code then keeps the written dict as the cache.</text>
</svg>'''


# ---------------------------------------------------------------- page

def build():
    summ_rows, a, b, p_f, p_u = summary_table()
    fc_h1 = DATA['harness-01'][1]
    gd = {w['workload']: w for w in fc_h1['bench']['workloads']}['get_doc_ids_json']
    ref_ms = gd['ref_median_s'] / 59 * 1000
    new_ms = gd['cand_median_s'] / 59 * 1000
    machine = fc_h1.get('machine', {})
    tpl = open(os.path.join(ROOT, 'report', 'report_template.html'), encoding='utf-8').read()
    out = (tpl.replace('{{RUN_TABLE}}', run_table())
              .replace('{{WORKLOAD_TABLE}}', workload_table())
              .replace('{{SUMMARY_ROWS}}', summ_rows)
              .replace('{{FIG_SPEEDUPS}}', fig_speedups())
              .replace('{{FIG_DESIGN}}', fig_design())
              .replace('{{FIG_READPATH}}', fig_readpath())
              .replace('{{REF_MS}}', f'{ref_ms:.1f}')
              .replace('{{NEW_MS}}', f'{new_ms:.2f}')
              .replace('{{GD_X}}', f'{gd["speedup"]:.0f}')
              .replace('{{P_FISHER}}', f'{p_f:.2f}')
              .replace('{{P_MWU}}', f'{p_u:.2f}')
              .replace('{{MACHINE}}', html.escape(json.dumps(machine)[:200])))
    open(os.path.join(ROOT, 'report', 'report.html'), 'w', encoding='utf-8').write(out)
    print('wrote report/report.html', f'fisher={p_f:.3f} mwu={p_u:.3f}', machine)


if __name__ == '__main__':
    build()
