import os, json, webbrowser
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
BASE = os.path.dirname(__file__)
JOURNAL_PATH = os.path.join(BASE, "trade_journal.json")

def _load():
    if os.path.exists(JOURNAL_PATH):
        with open(JOURNAL_PATH) as f:
            return json.load(f)
    return {"trades": []}

def _style():
    return """<style>
*{margin:0;padding:0;box-sizing:border-box}
body{background:#0d1117;color:#c9d1d9;font-family:Segoe UI,sans-serif;padding:20px}
.container{max-width:960px;margin:0 auto}
h1{color:#58a6ff;font-size:24px;margin-bottom:20px}
h2{color:#58a6ff;font-size:18px;margin:16px 0 12px}
.card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:20px;margin-bottom:16px}
.stat{background:#0d1117;border:1px solid #21262d;border-radius:6px;padding:12px;text-align:center}
.g{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;margin:8px 0}
.lbl{font-size:11px;color:#8b949e;margin-bottom:4px;text-transform:uppercase}
.vl{font-size:20px;font-weight:600}
.green{color:#3fb950}
.red{color:#f85149}
.yellow{color:#d29922}
table{width:100%;border-collapse:collapse;font-size:13px}
th{background:#0d1117;padding:8px 10px;text-align:left;color:#8b949e;border-bottom:2px solid #30363d}
td{padding:7px 10px;border-bottom:1px solid #21262d}
.win{color:#3fb950;font-weight:600}
.loss{color:#f85149;font-weight:600}
.pending{color:#d29922;font-weight:600}
.nav{display:flex;gap:8px;margin-bottom:20px;flex-wrap:wrap}
.nav a{padding:8px 16px;border-radius:6px;background:#161b22;border:1px solid #30363d;color:#c9d1d9;text-decoration:none;font-size:13px}
.nav a:hover{background:#1f6feb40}
a{color:#58a6ff;text-decoration:none}
a:hover{text-decoration:underline}
</style>"""

def open_journal():
    data = _load()
    trades = data.get("trades", [])
    rows = ""
    for t in reversed(trades[-50:]):
        sts = t.get("status", "?")
        cl = "win" if sts == "correct" else ("loss" if sts == "wrong" else "pending")
        lbl = "WIN" if sts == "correct" else ("LOSS" if sts == "wrong" else "?")
        ep = f"{t['exit_price']:.2f}" if t.get("exit_price") else ""
        pnl = f"{t['pnl_pct']:+.2f}%" if t.get("pnl_pct") is not None else ""
        cfl = t.get("conflict", "")
        rows += f"<tr><td>{t['id']}</td><td>{t['date']}</td><td>{t['direction']}</td><td>{t['entry']:.2f}</td><td>{ep}</td><td class='{cl}'>{pnl}</td><td>{cfl}</td><td class='{cl}'>{lbl}</td></tr>"

    wr = f"{data['correct']/(data['correct']+data['wrong'])*100:.1f}%" if (data['correct']+data['wrong']) > 0 else "--"
    html = f"""<!DOCTYPE html><html lang=en><head><meta charset=UTF-8><title>Trade Journal</title>{_style()}</head><body>
<div class=container>
<h1>TRADE JOURNAL</h1>
<div class=nav>
<a href='javascript:location.reload()'>Refresh</a>
<a href='#' onclick="fetch('/?view=report')">Report</a>
<a href='#' onclick="fetch('/?view=dashboard')">Dashboard</a>
</div>
<div class=card>
<div class=g>
<div class=stat><div class=lbl>Total</div><div class=vl>{data.get('total',0)}</div></div>
<div class=stat><div class=lbl>Win Rate</div><div class='vl green'>{wr}</div></div>
<div class=stat><div class=lbl>Pending</div><div class='vl yellow'>{data.get('pending',0)}</div></div>
</div>
<table><tr><th>#</th><th>Date</th><th>Dir</th><th>Entry</th><th>Exit</th><th>P&amp;L%</th><th>Conflict</th><th>Status</th></tr>{rows}</table>
</div></div></body></html>"""

    path = os.path.join(BASE, "journal.html")
    with open(path, "w") as f:
        f.write(html)
    webbrowser.open(f"file://{os.path.abspath(path)}")
    print(f"  Journal opened in browser")

def open_report(period="daily"):
    data = _load()
    trades = data.get("trades", [])

    now = datetime.now(IST)
    if period == "daily":
        today = now.strftime("%Y-%m-%d")
        filtered = [t for t in trades if t.get("date") == today]
        label = f"Daily Report - {today}"
    elif period == "weekly":
        week_ago = (now - timedelta(days=7)).strftime("%Y-%m-%d")
        filtered = [t for t in trades if t.get("date") >= week_ago]
        label = f"Weekly Report - {week_ago} to {now.strftime('%Y-%m-%d')}"
    elif period == "monthly":
        ym = now.strftime("%Y-%m")
        filtered = [t for t in trades if t.get("date", "").startswith(ym)]
        label = f"Monthly Report - {ym}"
    else:
        filtered = trades
        label = "All-Time Report"

    executed = [t for t in filtered if t.get("status") in ("correct", "wrong")]
    wins = sum(1 for t in executed if t["status"] == "correct")
    pnl = sum(t["pnl_pct"] for t in executed if t["pnl_pct"] is not None)
    wr = f"{wins/len(executed)*100:.1f}%" if executed else "--"
    pnl_str = f"{pnl:+.2f}%" if executed else "--"
    pnl_cls = "green" if pnl > 0 else ("red" if pnl < 0 else "yellow")
    gp = sum(p for t in executed if t.get("pnl_pct") and t["pnl_pct"] > 0 for p in [t["pnl_pct"]])
    gl = sum(abs(p) for t in executed if t.get("pnl_pct") and t["pnl_pct"] < 0 for p in [t["pnl_pct"]])
    pf = f"{gp/gl:.2f}x" if gl else "&infin;"
    pending = sum(1 for t in filtered if t["status"] == "pending")

    rows = ""
    for t in reversed(filtered[-50:]):
        sts = t.get("status", "?")
        cl = "win" if sts == "correct" else ("loss" if sts == "wrong" else "pending")
        lbl = "WIN" if sts == "correct" else ("LOSS" if sts == "wrong" else "?")
        ep = f"{t['exit_price']:.2f}" if t.get("exit_price") else ""
        pnl_t = f"{t['pnl_pct']:+.2f}%" if t.get("pnl_pct") is not None else ""
        rows += f"<tr><td>{t['id']}</td><td>{t['date']}</td><td>{t['direction']}</td><td>{t['entry']:.2f}</td><td>{ep}</td><td class='{cl}'>{pnl_t}</td><td class='{cl}'>{lbl}</td></tr>"

    html = f"""<!DOCTYPE html><html lang=en><head><meta charset=UTF-8><title>{label}</title>{_style()}</head><body>
<div class=container>
<h1>{label}</h1>
<div class=nav>
<a href='javascript:location.reload()'>Refresh</a>
</div>
<div class=card>
<div class=g>
<div class=stat><div class=lbl>Signals</div><div class=vl>{len(filtered)}</div></div>
<div class=stat><div class=lbl>Executed</div><div class=vl>{len(executed)}</div></div>
<div class=stat><div class=lbl>Pending</div><div class='vl yellow'>{pending}</div></div>
</div>
<div class=g>
<div class=stat><div class=lbl>Win Rate</div><div class='vl green'>{wr}</div></div>
<div class=stat><div class=lbl>P&amp;L</div><div class='vl {pnl_cls}'>{pnl_str}</div></div>
<div class=stat><div class=lbl>Profit Factor</div><div class=vl>{pf}</div></div>
</div>
<table><tr><th>#</th><th>Date</th><th>Dir</th><th>Entry</th><th>Exit</th><th>P&amp;L%</th><th>Status</th></tr>{rows}</table>
</div></div></body></html>"""

    path = os.path.join(BASE, "report.html")
    with open(path, "w") as f:
        f.write(html)
    webbrowser.open(f"file://{os.path.abspath(path)}")
    print(f"  Report opened in browser")

def open_analyze():
    from analyze import analyze
    r = analyze()
    if "error" in r:
        html = f"<!DOCTYPE html><html><body><h2>{r['error']}</h2></body></html>"
    else:
        rows_conf = ""
        for br in ("60-70", "70-80", "80-90", "90-100"):
            b = r.get("by_confidence", {}).get(br)
            if b:
                rows_conf += f"<tr><td>{br}</td><td>{b['trades']}</td><td>{b['wins']}</td><td class=green>{b['win_rate']:.1f}%</td></tr>"

        rows_day = ""
        for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"):
            d = r.get("by_day", {}).get(day)
            if d:
                dc = "green" if d['pnl'] > 0 else "red"
                rows_day += f"<tr><td>{day}</td><td>{d['trades']}</td><td class=green>{d['win_rate']:.1f}%</td><td class={dc}>{d['pnl']:+.2f}%</td></tr>"

        rows_dir = ""
        for d in ("BUY", "SELL"):
            k = f"by_{d.lower()}"
            if k in r:
                rows_dir += f"<tr><td>{d}</td><td>{r[k]['trades']}</td><td>{r[k]['wins']}</td><td class=green>{r[k]['win_rate']:.1f}%</td></tr>"

        rows_cfl = ""
        for c in ("LOW", "MIXED", "HIGH"):
            k = f"by_{c.lower()}_conflict"
            if k in r:
                rows_cfl += f"<tr><td>{c}</td><td>{r[k]['trades']}</td><td>{r[k]['wins']}</td><td class=green>{r[k]['win_rate']:.1f}%</td></tr>"

        rows_mon = ""
        for ym, d in r.get("by_month", {}).items():
            mc = "green" if d['pnl'] > 0 else "red"
            rows_mon += f"<tr><td>{ym}</td><td>{d['trades']}</td><td class=green>{d['win_rate']:.1f}%</td><td class={mc}>{d['pnl']:+.2f}%</td></tr>"

        pnl_cls = "green" if r['total_pnl'] > 0 else ("red" if r['total_pnl'] < 0 else "yellow")
        html = f"""<!DOCTYPE html><html lang=en><head><meta charset=UTF-8><title>Analysis</title>{_style()}</head><body>
<div class=container>
<h1>PERFORMANCE ANALYSIS</h1>
<div class=card>
<div class=g>
<div class=stat><div class=lbl>Total Trades</div><div class=vl>{r['total']}</div></div>
<div class=stat><div class=lbl>Executed</div><div class=vl>{r['executed']}</div></div>
<div class=stat><div class=lbl>Pending</div><div class='vl yellow'>{r['pending']}</div></div>
</div>
<div class=g>
<div class=stat><div class=lbl>Win Rate</div><div class='vl green'>{r['win_rate']:.1f}%</div></div>
<div class=stat><div class=lbl>Total P&amp;L</div><div class='vl {pnl_cls}'>{r['total_pnl']:+.2f}%</div></div>
<div class=stat><div class=lbl>Profit Factor</div><div class=vl>{r['profit_factor']:.2f}x</div></div>
</div>
<div class=g>
<div class=stat><div class=lbl>Avg P&amp;L</div><div class=vl>{r['avg_pnl']:+.2f}%</div></div>
<div class=stat><div class=lbl>Avg R:R</div><div class=vl>{r['avg_rr']:.2f}</div></div>
<div class=stat><div class=lbl>Best/Worst</div><div class=vl>{r['best_trade']:+.2f}% / {r['worst_trade']:+.2f}%</div></div>
</div>
</div>
<div class=card><h2>By Confidence Bracket</h2><table><tr><th>Bracket</th><th>Trades</th><th>Wins</th><th>Win Rate</th></tr>{rows_conf}</table></div>
<div class=card><h2>By Direction</h2><table><tr><th>Direction</th><th>Trades</th><th>Wins</th><th>Win Rate</th></tr>{rows_dir}</table></div>
<div class=card><h2>By Conflict Score</h2><table><tr><th>Conflict</th><th>Trades</th><th>Wins</th><th>Win Rate</th></tr>{rows_cfl}</table></div>
<div class=card><h2>By Day of Week</h2><table><tr><th>Day</th><th>Trades</th><th>Win Rate</th><th>P&amp;L</th></tr>{rows_day}</table></div>
<div class=card><h2>Monthly</h2><table><tr><th>Month</th><th>Trades</th><th>Win Rate</th><th>P&amp;L</th></tr>{rows_mon}</table></div>
</div></body></html>"""

    path = os.path.join(BASE, "analysis.html")
    with open(path, "w") as f:
        f.write(html)
    webbrowser.open(f"file://{os.path.abspath(path)}")
    print(f"  Analysis opened in browser")

def open_update():
    from journal import check_pending_trades, _load as jl
    data = jl()
    pending = [t for t in data.get("trades", []) if t["status"] == "pending"]
    if not pending:
        html = "<h2>No pending trades</h2>"
    else:
        import yfinance as yf
        df = yf.download("^NSEI", period="1d", interval="5m", progress=False)
        if df.empty:
            html = "<h2>No market data available</h2>"
        else:
            high = float(df["High"].max().iloc[0] if hasattr(df["High"].max(), 'iloc') else df["High"].max())
            low = float(df["Low"].min().iloc[0] if hasattr(df["Low"].min(), 'iloc') else df["Low"].min())
            updated = check_pending_trades(high, low)

            rows = ""
            for t in reversed(data["trades"][-50:]):
                sts = t.get("status", "?")
                cl = "win" if sts == "correct" else ("loss" if sts == "wrong" else "pending")
                lbl = "WIN" if sts == "correct" else ("LOSS" if sts == "wrong" else "?")
                ep = f"{t['exit_price']:.2f}" if t.get("exit_price") else ""
                pnl_t = f"{t['pnl_pct']:+.2f}%" if t.get("pnl_pct") is not None else ""
                rows += f"<tr><td>{t['id']}</td><td>{t['date']}</td><td>{t['direction']}</td><td>{t['entry']:.2f}</td><td>{ep}</td><td class='{cl}'>{pnl_t}</td><td class='{cl}'>{lbl}</td></tr>"

            updated_txt = f"<p style='color:#3fb950'>Updated {len(updated)} trade(s)</p>" if updated else "<p style='color:#8b949e'>No trades resolved</p>"
            html = f"""<!DOCTYPE html><html lang=en><head><meta charset=UTF-8><title>Update Results</title>{_style()}</head><body>
<div class=container><h1>TRADE UPDATE</h1><div class=card>
<div class=g>
<div class=stat><div class=lbl>High</div><div class=vl>{high:.2f}</div></div>
<div class=stat><div class=lbl>Low</div><div class=vl>{low:.2f}</div></div>
<div class=stat><div class=lbl>Pending</div><div class='vl yellow'>{len(pending)}</div></div>
</div>
{updated_txt}
<table><tr><th>#</th><th>Date</th><th>Dir</th><th>Entry</th><th>Exit</th><th>P&amp;L%</th><th>Status</th></tr>{rows}</table>
</div></div></body></html>"""

    path = os.path.join(BASE, "update.html")
    with open(path, "w") as f:
        f.write(html)
    webbrowser.open(f"file://{os.path.abspath(path)}")
    print(f"  Update result opened in browser")
