import os, sys, json, logging
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, render_template_string, request

IST = timezone(timedelta(hours=5, minutes=30))
BASE = os.path.dirname(__file__)
JOURNAL_PATH = os.path.join(BASE, "trade_journal.json")
SCAN_CACHE = {"data": None, "time": None}
COACH_CACHE = {"data": None, "time": None}
VALIDATE_CACHE = {"data": None, "time": None}

app = Flask(__name__)

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang=en>
<head>
<meta charset=UTF-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Nifty Trading Dashboard</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{background:#0d1117;color:#c9d1d9;font-family:Segoe UI,sans-serif;padding:20px}
.container{max-width:1200px;margin:0 auto}
h1{color:#58a6ff;font-size:24px;margin-bottom:8px}
.sub{color:#8b949e;font-size:13px;margin-bottom:20px}
.tabs{display:flex;gap:4px;margin-bottom:20px;flex-wrap:wrap}
.tab{padding:8px 18px;border-radius:6px;background:#161b22;border:1px solid #30363d;color:#c9d1d9;cursor:pointer;font-size:13px}
.tab:hover,.tab.active{background:#1f6feb40;border-color:#58a6ff}
.card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:20px;margin-bottom:16px}
.card h2{color:#58a6ff;font-size:16px;margin-bottom:12px}
.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:12px}
.stat{background:#0d1117;border:1px solid #21262d;border-radius:6px;padding:12px;text-align:center}
.lbl{font-size:11px;color:#8b949e;margin-bottom:4px;text-transform:uppercase}
.vl{font-size:20px;font-weight:600}
.green{color:#3fb950}
.red{color:#f85149}
.yellow{color:#d29922}
.blue{color:#58a6ff}
.scanner{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;margin-bottom:16px}
.asset{background:#0d1117;border:1px solid #21262d;border-radius:6px;padding:16px}
.asset h3{font-size:14px;margin-bottom:8px;color:#e6edf3}
.asset .sig{font-size:28px;font-weight:700}
.asset .row{display:flex;justify-content:space-between;padding:4px 0;font-size:13px}
.asset .label{color:#8b949e}
.asset .val{font-weight:600}
.badge{display:inline-block;padding:4px 12px;border-radius:4px;font-size:13px;font-weight:600}
.badge.buy{background:#003d1a;color:#3fb950}
.badge.sell{background:#3d0013;color:#f85149}
.badge.dunno{background:#1f2937;color:#8b949e}
table{width:100%;border-collapse:collapse;font-size:13px}
th{background:#0d1117;padding:8px 10px;text-align:left;color:#8b949e;border-bottom:2px solid #30363d}
td{padding:7px 10px;border-bottom:1px solid #21262d}
.win{color:#3fb950;font-weight:600}
.loss{color:#f85149;font-weight:600}
.pending{color:#d29922;font-weight:600}
.mono{font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap;line-height:1.5}
.coach-section{margin-top:8px}
.coach-section .line{padding:2px 0;font-size:13px}
.hidden{display:none}
@media(max-width:768px){.scanner{grid-template-columns:1fr}.g{grid-template-columns:1fr 1fr}}
</style>
</head>
<body>
<div class=container>
<h1>NIFTY TRADING DASHBOARD</h1>
<div class=sub id=clock>Loading...</div>

<div class=tabs>
<div class="tab active" onclick="showTab('live')">Live Signal</div>
<div class=tab onclick="showTab('scanner')">Scanner</div>
<div class=tab onclick="showTab('rankings')">Rankings</div>
<div class=tab onclick="showTab('compare')">Compare</div>
<div class=tab onclick="showTab('coach')">AI Coach</div>
<div class=tab onclick="showTab('journal')">Journal</div>
<div class=tab onclick="showTab('positions')">Positions</div>
</div>

<div id=tab-live>
<div class=card id=live-card><h2>Latest Signal</h2><div id=live-content><div class=mono>Loading...</div></div></div>
<div class=card><h2>Validation Log</h2><div id=validate-content style=font-size:13px>Loading...</div></div>
</div>

<div id=tab-scanner class=hidden>
<div class=card><h2>Multi-Asset Scanner</h2><div class=scanner id=scanner-grid>Loading...</div></div>
</div>

<div id=tab-rankings class=hidden>
<div class=card><h2>Scanner Ranking</h2><div id=ranking-content></div></div>
</div>

<div id=tab-compare class=hidden>
<div class=card><h2>Cross-Asset Comparison (Last 7 Days)</h2><div id=compare-content></div></div>
</div>

<div id=tab-coach class=hidden>
<div class=card><h2>AI Coach Report</h2><div id=coach-content class=mono>Loading...</div></div>
</div>

<div id=tab-journal class=hidden>
<div class=card><h2>Trade Journal</h2>
<div class=g id=journal-stats></div>
<table><thead><tr><th>#</th><th>Date</th><th>Dir</th><th>Entry</th><th>Exit</th><th>P&L%</th><th>Regime</th><th>TF</th><th>Validation</th><th>Status</th></tr></thead><tbody id=journal-rows></tbody></table>
</div>
</div>

<div id=tab-positions class=hidden>
<div class=card><h2>Paper Trading Positions</h2>
<div class=g id=pos-stats></div>
<div id=pos-open></div>
<div id=pos-closed></div>
</div>
</div>

</div>

<script>
function $(id){return document.getElementById(id)}
function showTab(name){document.querySelectorAll('.tab').forEach(t=>t.classList.remove('active'));document.querySelectorAll('[id^=tab-]').forEach(t=>t.classList.add('hidden'));document.querySelector(`.tab[onclick*="'${name}'"]`).classList.add('active');$('tab-'+name).classList.remove('hidden')}
async function fetchJSON(url){try{const r=await fetch(url);return await r.json()}catch(e){return{error:e.message}}}

async function refresh(){
  const now=new Date().toLocaleString('en-IN',{timeZone:'Asia/Kolkata'});
  $('clock').textContent='Last Updated: '+now+' | Auto-refresh every 30s';

  const [sig,scanResp,coach,jnl,val,pos,rankResp,compResp]=await Promise.all([
    fetchJSON('/api/signal'),fetchJSON('/api/scan'),fetchJSON('/api/coach'),
    fetchJSON('/api/trades'),fetchJSON('/api/validate'),fetchJSON('/api/positions'),
    fetchJSON('/api/ranking'),fetchJSON('/api/compare')
  ]);

  if(sig&&!sig.error){
    const s=sig;
    const cls=s.signal=='BUY'?'buy':'sell';
    const decCls=s.decision=='TRADE'?'green':'yellow';
    $('live-content').innerHTML=
      `<div style="font-size:32px;font-weight:700;margin-bottom:12px"><span class="badge ${cls}">${s.signal||'N/A'}</span> <span style="font-size:24px;color:#e6edf3">₹${s.ltp||'N/A'}</span></div>`+
      `<div class=g style="margin-top:12px">`+
      `<div class=stat><div class=lbl>Confidence</div><div class=vl>${s.confidence||0}%</div></div>`+
      `<div class=stat><div class=lbl>SL</div><div class=vl class=red>${s.sl||'N/A'}</div></div>`+
      `<div class=stat><div class=lbl>Target</div><div class=vl class=green>${s.target||'N/A'}</div></div>`+
      `<div class=stat><div class=lbl>RR</div><div class=vl>${s.rr||0}</div></div>`+
      `</div>`+
      `<div class=g style="margin-top:8px">`+
      `<div class=stat><div class=lbl>Regime</div><div class=vl style=font-size:14px>${s.regime||'N/A'}</div></div>`+
      `<div class=stat><div class=lbl>TF Alignment</div><div class=vl style=font-size:14px>${s.tf_alignment||'N/A'}</div></div>`+
      `<div class=stat><div class=lbl>Strategy</div><div class=vl style=font-size:14px>${s.strategy||'N/A'}</div></div>`+
      `<div class=stat><div class=lbl>Decision</div><div class=vl class=${decCls}>${s.decision||'SKIP'}</div></div>`+
      `</div>`;
  }

  if(scanResp&&!scanResp.error){
    const scan=scanResp.results||scanResp;
    let html='';
    for(const[name,data]of Object.entries(scan)){
      if(data.error){html+=`<div class=asset><h3>${name}</h3><div class=red>${data.error}</div></div>`;continue}
      const cls=data.signal=='BUY'?'buy':(data.signal=='SELL'?'sell':'dunno');
      const confCls=data.confidence>=80?'green':(data.confidence>=60?'yellow':'red');
      html+=`<div class=asset><h3>${name}</h3>`+
        `<div class="sig badge ${cls}" style="font-size:24px;margin-bottom:8px">${data.signal}</div>`+
        `<div class=row><span class=label>LTP</span><span class=val>₹${data.ltp}</span></div>`+
        `<div class=row><span class=label>Confidence</span><span class="val ${confCls}">${data.confidence}%</span></div>`+
        `<div class=row><span class=label>SL / Target</span><span class=val>${data.sl} / ${data.target}</span></div>`+
        `<div class=row><span class=label>RR</span><span class=val>${data.rr}</span></div>`+
        `<div class=row><span class=label>Regime</span><span class=val>${data.regime}</span></div>`+
        `<div class=row><span class=label>TF</span><span class=val>${data.tf_alignment}</span></div>`+
        `<div class=row><span class=label>Strategy</span><span class=val>${data.strategy}</span></div>`+
        `<div class=row><span class=label>ML/Tech/Options</span><span class=val>${data.ml_conf}% / ${data.bias} / ${data.options_score}</span></div>`+
        `</div>`;
    }
    $('scanner-grid').innerHTML=html;
  }

  if(rankResp&&rankResp.ranking){
    let rhtml='';
    const medals=['Trophy','2nd','3rd'];
    for(const r of rankResp.ranking){
      const medal=r.rank<=3?medals[r.rank-1]:`#${r.rank}`;
      const sigCls=r.signal=='BUY'?'buy':(r.signal=='SELL'?'sell':'dunno');
      const riskCls=r.risk=='low'?'green':(r.risk=='medium'?'yellow':'red');
      rhtml+=`<div class=asset style="border-color:${r.rank==1?'#3fb950':(r.rank==2?'#58a6ff':'#30363d')}">`+
        `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">`+
        `<h3 style="margin:0">${medal} ${r.name}</h3>`+
        `<span class="badge ${sigCls}" style="font-size:16px">${r.signal}</span></div>`+
        `<div class=row><span class=label>Score</span><span class="val ${sigCls}">${r.score}</span></div>`+
        `<div class=row><span class=label>Confidence</span><span class=val>${r.confidence}%</span></div>`+
        `<div class=row><span class=label>Risk</span><span class="val ${riskCls}">${r.risk}</span></div>`+
        `<div class=row><span class=label>RR</span><span class=val>${r.rr}</span></div>`+
        `<div class=row><span class=label>Regime</span><span class=val>${r.regime}</span></div>`+
        `<div class=row><span class=label>TF</span><span class=val>${r.tf_alignment}</span></div>`+
        `<div class=row><span class=label>LTP</span><span class=val>${r.ltp}</span></div>`+
        `</div>`;
    }
    $('ranking-content').innerHTML=`<div class=scanner>${rhtml}</div>`;
  }

  if(compResp&&!compResp.error){
    let chtml='<table><tr><th>Asset</th><th>Signals</th><th>Executed</th><th>Wins</th><th>Losses</th><th>Win Rate</th><th>Avg Conf</th><th>P&L%</th><th>Regimes</th></tr>';
    for(const[asset,data]of Object.entries(compResp)){
      const wrCls=data.win_rate>=60?'green':(data.win_rate>=40?'yellow':'red');
      const pnlCls=data.pnl>=0?'green':'red';
      chtml+=`<tr><td><strong>${asset}</strong></td><td>${data.signals}</td><td>${data.executed}</td><td class=green>${data.wins}</td><td class=red>${data.losses}</td><td class=${wrCls}>${data.win_rate}%</td><td>${data.avg_conf}%</td><td class=${pnlCls}>${data.pnl}%</td><td>${data.regimes_seen.join(', ')||'-'}</td></tr>`;
    }
    chtml+='</table>';
    $('compare-content').innerHTML=chtml;
  }

  if(coach&&!coach.error){
    $('coach-content').textContent=coach.report||'No trades';
  }

  if(jnl&&!jnl.error){
    const d=jnl;
    $('journal-stats').innerHTML=
      `<div class=stat><div class=lbl>Total</div><div class=vl>${d.total||0}</div></div>`+
      `<div class=stat><div class=lbl>Win Rate</div><div class="vl ${d.win_rate>=50?'green':'red'}">${d.win_rate||0}%</div></div>`+
      `<div class=stat><div class=lbl>P&L</div><div class="vl ${d.pnl>=0?'green':'red'}">${d.pnl||0}%</div></div>`+
      `<div class=stat><div class=lbl>Open</div><div class=vl class=yellow>${d.open||0}</div></div>`;
    let rows='';
    for(const t of d.trades){
      const cls=t.status=='correct'?'win':(t.status=='wrong'?'loss':'pending');
      const lbl=t.status=='correct'?'WIN':(t.status=='wrong'?'LOSS':'?');
      const ep=t.exit_price?t.exit_price.toFixed(2):'';
      const pnl=t.pnl_pct!=null?t.pnl_pct.toFixed(2)+'%':'';
      const val=t.validation?t.validation.reason:'-';
      const valShort=val.length>40?val.slice(0,40)+'...':val;
      rows+=`<tr><td>${t.id}</td><td>${t.date}</td><td>${t.direction}</td><td>${t.entry.toFixed(2)}</td><td>${ep}</td><td class=${cls}>${pnl}</td><td>${t.regime||'-'}</td><td>${t.tf_alignment||'-'}</td><td title="${val}">${valShort}</td><td class=${cls}>${lbl}</td></tr>`;
    }
    $('journal-rows').innerHTML=rows;
  }

  if(val&&!val.error){
    let vhtml='';
    if(val.validated&&val.validated.length){
      for(const v of val.validated.slice(-5).reverse()){
        const tag=v.display||(v.status=='correct'?'TARGET HIT':'SL HIT');
        vhtml+=`<div style="padding:4px 0;border-bottom:1px solid #21262d">Signal #${v.id} ${v.direction} | ${tag} | P&L: ${v.pnl||'N/A'}%<br><span style=color:#8b949e;font-size:12px>→ ${v.reason||'N/A'}</span></div>`;
      }
    }else{
      vhtml='<div style=color:#8b949e>No trades validated yet</div>';
    }
    $('validate-content').innerHTML=vhtml;
  }

  if(pos&&!pos.error){
    const p=pos;
    $('pos-stats').innerHTML=
      `<div class=stat><div class=lbl>Open</div><div class=vl class=yellow>${p.open_count||0}</div></div>`+
      `<div class=stat><div class=lbl>Day P&L</div><div class="vl ${p.day_pnl>=0?'green':'red'}">${p.day_pnl||0}%</div></div>`+
      `<div class=stat><div class=lbl>Total P&L</div><div class="vl ${p.total_pnl>=0?'green':'red'}">${p.total_pnl||0}%</div></div>`+
      `<div class=stat><div class=lbl>Capital</div><div class=vl>₹${p.capital||0}</div></div>`;
    let ohtml='';
    if(p.open&&p.open.length){
      ohtml+='<h3 style="margin:12px 0 8px;color:#d29922">Open Positions</h3><table><tr><th>#</th><th>Symbol</th><th>Dir</th><th>Entry</th><th>SL</th><th>Target</th><th>PnL%</th></tr>';
      for(const o of p.open){
        const pnlCls=o.current_pnl>=0?'green':'red';
        ohtml+=`<tr><td>${o.id}</td><td>${o.symbol}</td><td>${o.direction}</td><td>${o.entry}</td><td class=red>${o.sl}</td><td class=green>${o.target}</td><td class=${pnlCls}>${o.current_pnl}%</td></tr>`;
      }
      ohtml+='</table>';
    }
    $('pos-open').innerHTML=ohtml;
    let chtml='';
    if(p.closed&&p.closed.length){
      chtml+='<h3 style="margin:12px 0 8px;color:#8b949e">Recent Closed</h3><table><tr><th>#</th><th>Dir</th><th>Entry</th><th>Exit</th><th>PnL%</th><th>Reason</th></tr>';
      for(const c of p.closed.slice(-10).reverse()){
        const pnlCls=c.pnl_pct>=0?'green':'red';
        chtml+=`<tr><td>${c.id}</td><td>${c.direction}</td><td>${c.entry}</td><td>${c.exit_price||''}</td><td class=${pnlCls}>${c.pnl_pct}%</td><td>${c.close_reason||''}</td></tr>`;
      }
      chtml+='</table>';
    }
    $('pos-closed').innerHTML=chtml;
  }
}

refresh();
setInterval(refresh,30000);
</script>
</body>
</html>"""

def _load_journal():
    if os.path.exists(JOURNAL_PATH):
        try:
            with open(JOURNAL_PATH) as f:
                return json.load(f)
        except Exception:
            pass
    return {"trades": [], "total": 0, "correct": 0, "wrong": 0, "pending": 0}

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route("/api/signal")
def api_signal():
    from journal import _load as jl
    data = jl()
    last = data.get("trades", [])
    if not last:
        return jsonify({"signal": "N/A", "ltp": 0, "confidence": 0, "decision": "N/A"})
    t = last[-1]
    return jsonify({
        "signal": t.get("direction", "N/A"),
        "ltp": t.get("entry", 0),
        "sl": t.get("sl", 0),
        "target": t.get("target", 0),
        "confidence": t.get("confidence", 0),
        "rr": t.get("rr_ratio", 0),
        "regime": t.get("regime", "N/A"),
        "tf_alignment": t.get("tf_alignment", "N/A"),
        "strategy": t.get("strategy", "N/A"),
        "decision": "TRADE" if t.get("status") == "pending" else "SKIP",
    })

@app.route("/api/scan")
def api_scan():
    from scanner import AssetScanner
    s = AssetScanner()
    r = s.scan_with_ranking()
    return jsonify(r)

@app.route("/api/ranking")
def api_ranking():
    from scanner import AssetScanner
    s = AssetScanner()
    r = s.scan_with_ranking()
    return jsonify({"ranking": r.get("ranking", [])})

@app.route("/api/compare")
def api_compare():
    from scanner import AssetScanner
    s = AssetScanner()
    c = s.compare_history(7)
    return jsonify(c)

@app.route("/api/coach")
def api_coach():
    from ai_coach import weekly_report, format_coach_report
    r = weekly_report(1)
    report = format_coach_report(r) if r else "No trade data available."
    return jsonify({"report": report})

@app.route("/api/trades")
def api_trades():
    data = _load_journal()
    trades = data.get("trades", [])
    executed = [t for t in trades if t.get("status") in ("correct", "wrong")]
    wins = sum(1 for t in executed if t["status"] == "correct")
    pnl = sum(t.get("pnl_pct", 0) or 0 for t in executed)
    wr = round(wins / len(executed) * 100, 1) if executed else 0
    open_count = sum(1 for t in trades if t.get("status") == "pending")
    return jsonify({
        "total": len(trades),
        "win_rate": wr,
        "pnl": round(pnl, 2),
        "open": open_count,
        "trades": [{
            "id": t.get("id"),
            "date": t.get("date"),
            "direction": t.get("direction"),
            "entry": t.get("entry"),
            "exit_price": t.get("exit_price"),
            "pnl_pct": t.get("pnl_pct"),
            "status": t.get("status"),
            "regime": t.get("regime"),
            "tf_alignment": t.get("tf_alignment"),
            "validation": t.get("validation"),
        } for t in reversed(trades[-50:])],
    })

@app.route("/api/validate")
def api_validate():
    from validation import validate_pending_trades
    validated = validate_pending_trades()
    return jsonify({"validated": validated or []})

@app.route("/api/positions")
def api_positions():
    from papertrade import PaperTrader
    pt = PaperTrader()
    pos = pt.all_positions()
    summary = pt.daily_summary()
    return jsonify({
        "open_count": len(pos.get("open", [])),
        "day_pnl": summary.get("day_pnl", 0),
        "total_pnl": summary.get("total_pnl", 0),
        "capital": summary.get("capital", 0),
        "open": pos.get("open", []),
        "closed": pos.get("closed", []),
    })

@app.route("/api/refresh")
def api_refresh():
    from validation import validate_pending_trades
    validated = validate_pending_trades()
    from scanner import AssetScanner
    s = AssetScanner()
    scan = s.scan()
    return jsonify({
        "validated": len(validated) if validated else 0,
        "scanned": len(scan) if scan else 0,
    })

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"  Dashboard: http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=False)
