import os, json, webbrowser
from datetime import datetime

BASE = os.path.dirname(__file__)

def _load():
    path = os.path.join(BASE, "trade_journal.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)

def build():
    data = _load()
    now = datetime.now().strftime("%A, %d %b %Y %I:%M %p IST")

    dir_ = data.get("_last_signal", "?")
    dir_cls = "buy" if dir_ == "BUY" else "sell"
    price = data.get("_last_price", 0)
    entry = data.get("_last_entry", 0)
    sl = data.get("_last_sl", 0)
    target = data.get("_last_target", 0)
    conf = data.get("_last_adjusted_conf", 0)
    rr = data.get("_last_rr", 0)
    dec = data.get("_last_decision", "SKIP")
    cc = "green" if conf >= 80 else "yellow"
    dc = "green" if dec == "TRADE" else "red"
    ml = data.get("_last_ml_conf", 0)
    tech = data.get("_last_bias", 0)
    opt = data.get("_last_options_score", 0)
    base = data.get("_last_final_conf", 0)
    news_adj = data.get("_last_news_adj", 0)
    news_lbl = data.get("_last_news_label", "News")

    if abs(news_adj) > 0:
        nc = "green" if news_adj > 0 else "red"
        nl = f"<tr><td>{news_lbl}</td><td class='{nc}'>{news_adj:+.1f}%</td></tr>"
    else:
        nl = ""

    obv = data.get("_last_obv_dir", "?")
    vwap = data.get("_last_vwap_dist", 0)
    vwc = "green" if vwap > 0 else "red"
    vol = data.get("_last_vol_ratio", 0)
    vs = " &#9889;" if data.get("_last_vol_spike", 0) else ""

    cfl = data.get("_last_conflict_display", "LOW")
    st = data.get("_last_short_trend", "")
    stck = "+" if st == dir_ else ("x" if st else "~")
    stc = "green" if st == dir_ else ("red" if st and st != "NEUTRAL" else "yellow")
    dt = data.get("_last_daily_trend", "")
    dtck = "+" if dt == dir_ else ("x" if dt else "~")
    dtc = "green" if dt == dir_ else ("red" if dt and dt != "NEUTRAL" else "yellow")
    nt = data.get("_last_news_trend", "")
    ntck = "+" if nt == dir_ else ("x" if nt else "~")
    ntc = "green" if nt == dir_ else ("red" if nt and nt != "NEUTRAL" else "yellow")
    ag = data.get("_last_agreements", 0)
    dg = data.get("_last_disagrees", 0)
    rec = data.get("_last_rec", "")

    jtr = ""
    trades = data.get("trades", [])
    for tr in reversed(trades[-30:]):
        sts = tr.get("status", "?")
        cl = "win" if sts == "correct" else ("loss" if sts == "wrong" else "pending")
        lbl = "WIN" if sts == "correct" else ("LOSS" if sts == "wrong" else "?")
        ep = f"{tr['exit_price']:.2f}" if tr.get("exit_price") else ""
        pnl = f"{tr['pnl_pct']:+.2f}%" if tr.get("pnl_pct") is not None else ""
        cfl_j = tr.get("conflict", "")
        jtr += f"<tr><td>{tr['id']}</td><td>{tr['date']}</td><td>{tr['direction']}</td><td>{tr['entry']:.2f}</td><td>{ep}</td><td class='{cl}'>{pnl}</td><td>{cfl_j}</td><td class='{cl}'>{lbl}</td></tr>"

    executed = [t for t in trades if t.get("status") in ("correct", "wrong")]
    if executed:
        wins = sum(1 for t in executed if t["status"] == "correct")
        wr = f"{wins/len(executed)*100:.1f}%"
        pnl_total = sum(t["pnl_pct"] for t in executed if t["pnl_pct"] is not None)
        pnl_str = f"{pnl_total:+.2f}%"
        pnl_cls = "green" if pnl_total > 0 else ("red" if pnl_total < 0 else "yellow")
        gp = sum(p for t in executed if t.get("pnl_pct") and t["pnl_pct"] > 0 for p in [t["pnl_pct"]])
        gl = sum(abs(p) for t in executed if t.get("pnl_pct") and t["pnl_pct"] < 0 for p in [t["pnl_pct"]])
        pf = f"{gp/gl:.2f}x" if gl else "&#8734;"
        wr_cls = "green" if wins/len(executed) >= 0.5 else "red"
    else:
        wr = "--"
        pnl_str = "--"
        pnl_cls = "yellow"
        pf = "--"
        wr_cls = "yellow"

    path = os.path.join(BASE, "dashboard.html")
    with open(path, "w") as f:
        f.write("<!DOCTYPE html>\n<html lang=en>\n<head>\n<meta charset=UTF-8>\n<meta name=viewport content='width=device-width,initial-scale=1'>\n<title>Nifty Signal Dashboard</title>\n")
        f.write("<style>\n")
        f.write("*{margin:0;padding:0;box-sizing:border-box}\n")
        f.write("body{background:#0d1117;color:#c9d1d9;font-family:Segoe UI,sans-serif;padding:20px}\n")
        f.write(".container{max-width:960px;margin:0 auto}\n")
        f.write("h1{color:#58a6ff;font-size:24px;margin-bottom:20px}\n")
        f.write(".card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:20px;margin-bottom:16px}\n")
        f.write(".hdr{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px}\n")
        f.write(".badge{font-size:28px;font-weight:700;padding:4px 20px;border-radius:6px;display:inline-block}\n")
        f.write(".buy{background:#003d1a;color:#3fb950}\n")
        f.write(".sell{background:#3d0013;color:#f85149}\n")
        f.write(".price{font-size:22px;color:#e6edf3;margin-left:12px}\n")
        f.write(".g{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;margin-bottom:16px}\n")
        f.write(".stat{background:#0d1117;border:1px solid #21262d;border-radius:6px;padding:12px;text-align:center}\n")
        f.write(".lbl{font-size:11px;color:#8b949e;margin-bottom:4px;text-transform:uppercase}\n")
        f.write(".vl{font-size:20px;font-weight:600}\n")
        f.write(".green{color:#3fb950}\n")
        f.write(".red{color:#f85149}\n")
        f.write(".yellow{color:#d29922}\n")
        f.write("table{width:100%;border-collapse:collapse;font-size:14px}\n")
        f.write("td{padding:10px 14px;border-bottom:1px solid #21262d}\n")
        f.write("td:last-child{text-align:right;font-weight:600}\n")
        f.write(".sec{color:#58a6ff;font-size:15px;font-weight:600;margin:4px 0 12px}\n")
        f.write(".qr{display:flex;align-items:center;gap:12px;margin-bottom:6px}\n")
        f.write(".ql{width:150px;font-size:13px;color:#8b949e}\n")
        f.write(".jt{width:100%;border-collapse:collapse;font-size:13px}\n")
        f.write(".jt th{background:#0d1117;padding:8px 10px;text-align:left;color:#8b949e;border-bottom:2px solid #30363d}\n")
        f.write(".jt td{padding:7px 10px;border-bottom:1px solid #21262d}\n")
        f.write(".win{color:#3fb950;font-weight:600}\n")
        f.write(".loss{color:#f85149;font-weight:600}\n")
        f.write(".pending{color:#d29922;font-weight:600}\n")
        f.write(".rr{margin-top:16px;padding-top:12px;border-top:1px solid #30363d;font-size:13px;color:#8b949e}\n")
        f.write("</style>\n</head>\n<body>\n<div class=container>\n")
        f.write(f"<h1>NIFTY 50 SIGNAL DASHBOARD</h1>\n")

        # Signal card
        f.write(f"<div class=card>\n<div class=hdr>\n<div><span class='badge {dir_cls}'>{dir_}</span><span class=price>&#8377;{price:.2f}</span></div>\n<div style=color:#8b949e;font-size:13px>{now}</div>\n</div>\n")
        f.write(f"<div class=g>\n<div class=stat><div class=lbl>Entry</div><div class=vl>{entry:.2f}</div></div>\n<div class=stat><div class=lbl>Stop Loss</div><div class='vl red'>{sl:.2f}</div></div>\n<div class=stat><div class=lbl>Target</div><div class='vl green'>{target:.2f}</div></div>\n</div>\n")
        f.write(f"<div class=g>\n<div class=stat><div class=lbl>Confidence</div><div class='vl {cc}'>{conf:.1f}%</div></div>\n<div class=stat><div class=lbl>R:R</div><div class='vl green'>{rr:.2f}</div></div>\n<div class=stat><div class=lbl>Decision</div><div class='vl {dc}'>{dec}</div></div>\n</div>\n</div>\n")

        # Breakdown card
        f.write(f"<div class=card>\n<div class=sec>CONFIDENCE BREAKDOWN</div>\n<table>\n")
        f.write(f"<tr><td>Machine Learning</td><td>{ml:.1f}%</td></tr>\n")
        f.write(f"<tr><td>Technical</td><td>{tech:+.3f}</td></tr>\n")
        f.write(f"<tr><td>Options Bias</td><td>{opt:+.3f}</td></tr>\n")
        f.write(f"<tr><td>Base Signal</td><td>{base:.1f}%</td></tr>\n")
        f.write(f"{nl}\n")
        f.write(f"<tr style='border-top:2px solid #30363d'><td><strong>Final Score</strong></td><td><strong>{conf:.1f}%</strong></td></tr>\n")
        f.write(f"<tr><td>Threshold</td><td>80.0%</td></tr>\n</table>\n")
        f.write(f"<div class=g style=margin-top:16px>\n")
        f.write(f"<div class=stat><div class=lbl>OBV</div><div class=vl>{obv}</div></div>\n")
        f.write(f"<div class=stat><div class=lbl>VWAP</div><div class='vl {vwc}'>{vwap:+.2f}%</div></div>\n")
        f.write(f"<div class=stat><div class=lbl>Volume</div><div class=vl>{vol:.2f}x{vs}</div></div>\n</div>\n</div>\n")

        # Quality card
        f.write(f"<div class=card>\n<div class=sec>SIGNAL QUALITY: {cfl}</div>\n")
        f.write(f"<div class=qr><div class=ql>Short-term</div><div class={stc}>{st} ({stck})</div></div>\n")
        f.write(f"<div class=qr><div class=ql>Daily Trend</div><div class={dtc}>{dt} ({dtck})</div></div>\n")
        f.write(f"<div class=qr><div class=ql>News Sentiment</div><div class={ntc}>{nt} ({ntck})</div></div>\n")
        f.write(f"<div class=rr>Agreements: {ag}/3 &middot; Conflicts: {dg}/3 &middot; <strong>Recommendation: {rec}</strong></div>\n</div>\n")

        # Performance card
        f.write(f"<div class=card>\n<div class=sec>PERFORMANCE ({len(trades)} total trades)</div>\n")
        f.write(f"<div class=g>\n")
        f.write(f"<div class=stat><div class=lbl>Win Rate</div><div class='vl {wr_cls}'>{wr}</div></div>\n")
        f.write(f"<div class=stat><div class=lbl>Total P&amp;L</div><div class='vl {pnl_cls}'>{pnl_str}</div></div>\n")
        f.write(f"<div class=stat><div class=lbl>Profit Factor</div><div class=vl>{pf}</div></div>\n</div>\n")
        if not executed:
            f.write("<div style=color:#8b949e;font-size:13px>No executed trades yet. Results appear after trade closure.</div>\n")
        f.write("</div>\n")

        # Journal card
        f.write(f"<div class=card>\n<div class=sec>TRADE JOURNAL</div>\n<table class=jt>\n")
        f.write("<tr><th>#</th><th>Date</th><th>Dir</th><th>Entry</th><th>Exit</th><th>P&amp;L%</th><th>CF</th><th>Status</th></tr>\n")
        f.write(f"{jtr}\n</table>\n</div>\n")

        f.write("<div class=card style=text-align:center>\n")
        f.write("<div style=color:#8b949e;font-size:13px>\n")
        f.write("<strong>Commands:</strong> report daily | report weekly | report monthly | analyze | csv | dashboard\n")
        f.write("</div>\n</div>\n</div>\n</body>\n</html>")

    webbrowser.open(f"file://{os.path.abspath(path)}")
    print(f"  Dashboard opened in browser")

if __name__ == "__main__":
    build()
