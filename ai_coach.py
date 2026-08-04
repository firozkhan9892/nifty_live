import json, os, logging
from datetime import datetime, timedelta, timezone
from collections import defaultdict

logging.basicConfig(level=logging.ERROR)
IST = timezone(timedelta(hours=5, minutes=30))
JOURNAL_PATH = os.path.join(os.path.dirname(__file__), "trade_journal.json")

def _load():
    if os.path.exists(JOURNAL_PATH):
        try:
            with open(JOURNAL_PATH) as f:
                return json.load(f)
        except (json.JSONDecodeError, ValueError, OSError):
            pass
    return {"trades": []}

def _get_week_range(date, weeks_back=1):
    ref = date - timedelta(days=date.weekday())
    start = ref - timedelta(weeks=weeks_back - 1)
    end = ref + timedelta(days=6)
    return start, end

def load_trades(period_weeks=1):
    data = _load()
    now = datetime.now(IST)
    start, end = _get_week_range(now, period_weeks)
    trades = []
    for t in data.get("trades", []):
        d = t.get("date", t["time"][:10]) if t.get("date") else t["time"][:10]
        try:
            td = datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=IST)
            if start <= td <= end:
                trades.append(t)
        except ValueError:
            pass
    return trades

def _executed(trades):
    return [t for t in trades if t.get("status") in ("correct", "wrong")]

def _wins(trades):
    return [t for t in trades if t.get("status") == "correct"]

def _losses(trades):
    return [t for t in trades if t.get("status") == "wrong"]

def weekly_report(period_weeks=1):
    trades = load_trades(period_weeks)
    executed = _executed(trades)
    wins = _wins(trades)
    losses = _losses(trades)
    if not executed:
        return None

    total_pnl = sum(t.get("pnl_pct", 0) or 0 for t in executed)
    win_rate = len(wins) / len(executed) * 100 if executed else 0
    gross_profit = sum(t.get("pnl_pct", 0) or 0 for t in wins)
    gross_loss = abs(sum(t.get("pnl_pct", 0) or 0 for t in losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (gross_profit if gross_profit > 0 else 0)

    running_peak = 0
    max_dd = 0
    cum = 0
    sorted_ex = sorted(executed, key=lambda x: (x.get("date", x["time"][:10]), x.get("time", "")))
    for t in sorted_ex:
        cum += t.get("pnl_pct", 0) or 0
        if cum > running_peak:
            running_peak = cum
        dd = running_peak - cum
        if dd > max_dd:
            max_dd = dd

    avg_rr = sum(t.get("rr_ratio", 0) or 0 for t in executed) / len(executed)
    avg_win_rr = sum(t.get("rr_ratio", 0) or 0 for t in wins) / len(wins) if wins else 0
    avg_loss_rr = sum(t.get("rr_ratio", 0) or 0 for t in losses) / len(losses) if losses else 0
    avg_conf = sum(t.get("confidence", 0) or 0 for t in executed) / len(executed)
    avg_win_conf = sum(t.get("confidence", 0) or 0 for t in wins) / len(wins) if wins else 0
    avg_loss_conf = sum(t.get("confidence", 0) or 0 for t in losses) / len(losses) if losses else 0

    regime_map = defaultdict(lambda: {"trades": 0, "wins": 0})
    for t in executed:
        reg = t.get("regime", "unknown")
        regime_map[reg]["trades"] += 1
        if t["status"] == "correct":
            regime_map[reg]["wins"] += 1
    regime_perf = {}
    for reg, v in regime_map.items():
        regime_perf[reg] = {
            "trades": v["trades"],
            "win_rate": round(v["wins"] / v["trades"] * 100, 1) if v["trades"] else 0,
        }

    tf_map = defaultdict(lambda: {"trades": 0, "wins": 0})
    for t in executed:
        tf = t.get("tf_alignment", "unknown")
        tf_map[tf]["trades"] += 1
        if t["status"] == "correct":
            tf_map[tf]["wins"] += 1
    tf_perf = {}
    for tf, v in tf_map.items():
        tf_perf[tf] = {
            "trades": v["trades"],
            "win_rate": round(v["wins"] / v["trades"] * 100, 1) if v["trades"] else 0,
        }

    strategy_map = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0})
    for t in executed:
        s = t.get("strategy", "unknown")
        strategy_map[s]["trades"] += 1
        strategy_map[s]["wins"] += 1 if t["status"] == "correct" else 0
        strategy_map[s]["pnl"] += t.get("pnl_pct", 0) or 0
    strategy_perf = {}
    for s, v in strategy_map.items():
        strategy_perf[s] = {
            "trades": v["trades"],
            "win_rate": round(v["wins"] / v["trades"] * 100, 1) if v["trades"] else 0,
            "pnl": round(v["pnl"], 2),
        }

    hour_map = defaultdict(lambda: {"trades": 0, "wins": 0})
    for t in executed:
        try:
            hour = int(t.get("time", "12:00").split(":")[0])
            period = "AM" if "AM" in t.get("time", "") else "PM"
            if period == "PM" and hour != 12:
                hour += 12
            elif period == "AM" and hour == 12:
                hour = 0
            bucket = f"{hour:02d}:00"
        except (ValueError, IndexError):
            bucket = "unknown"
        hour_map[bucket]["trades"] += 1
        if t["status"] == "correct":
            hour_map[bucket]["wins"] += 1
    time_perf = {}
    for h, v in sorted(hour_map.items()):
        wr = v["wins"] / v["trades"] * 100 if v["trades"] else 0
        if v["trades"] >= 2:
            time_perf[h] = {
                "trades": v["trades"],
                "win_rate": round(wr, 1),
            }

    best_setup = None
    best_wr = 0
    for reg, rv in regime_perf.items():
        for tf, tv in tf_perf.items():
            combo_trades = [t for t in executed if t.get("regime") == reg and t.get("tf_alignment") == tf]
            if len(combo_trades) >= 3:
                combo_wr = sum(1 for t in combo_trades if t["status"] == "correct") / len(combo_trades) * 100
                if combo_wr > best_wr:
                    best_wr = combo_wr
                    best_setup = {"regime": reg, "tf": tf, "trades": len(combo_trades), "win_rate": round(combo_wr, 1)}

    worst_setup = None
    worst_wr = 100
    for reg, rv in regime_perf.items():
        reg_losses = [t for t in executed if t.get("regime") == reg and t["status"] == "wrong"]
        if len(reg_losses) >= 2:
            times = defaultdict(int)
            for t in reg_losses:
                try:
                    hour = t.get("time", "").split(":")[0]
                    times[hour] += 1
                except (ValueError, IndexError):
                    pass
            if times:
                worst_hour = max(times, key=times.get)
                try:
                    st = datetime.strptime(worst_hour, "%I").strftime("%H")
                except ValueError:
                    st = worst_hour
                worst_setup = {
                    "regime": reg,
                    "time": st,
                    "losses": times[worst_hour],
                    "total_losses": len(reg_losses),
                }

    now = datetime.now(IST)
    start_date, end_date = _get_week_range(now, period_weeks)
    disciplined_trades = [t for t in executed if t.get("confidence", 0) or 0 >= 85]
    undisciplined_trades = [t for t in executed if (t.get("confidence", 0) or 0) < 85]
    disc_wr = sum(1 for t in disciplined_trades if t["status"] == "correct") / len(disciplined_trades) * 100 if disciplined_trades else 0
    undisc_wr = sum(1 for t in undisciplined_trades if t["status"] == "correct") / len(undisciplined_trades) * 100 if undisciplined_trades else 0

    discipline_score = round(min(10, disc_wr / 10), 1) if disciplined_trades else 5.0
    risk_score = round(min(10, 10 - max_dd / 2), 1) if max_dd < 20 else 1.0
    entry_score = round(min(10, avg_win_conf / 10), 1) if avg_win_conf else 5.0
    exit_score = round(min(10, avg_rr * 3), 1)
    overall = round((discipline_score + risk_score + entry_score + exit_score) / 4, 1)

    trend_regimes = [t for t in executed if t.get("regime") in ("trending_up", "trending_down")]
    sideways_regimes = [t for t in executed if t.get("regime") == "sideways"]
    volatile_regimes = [t for t in executed if t.get("regime") == "volatile"]

    return {
        "period": f"{start_date.strftime('%b %d')} - {end_date.strftime('%b %d, %Y')}",
        "week_number": now.isocalendar()[1],
        "pnl": round(total_pnl, 2),
        "pnl_pct": round(total_pnl, 2),
        "win_rate": round(win_rate, 1),
        "total_trades": len(executed),
        "wins": len(wins),
        "losses": len(losses),
        "profit_factor": round(profit_factor, 2),
        "max_drawdown": round(max_dd, 1),
        "avg_rr": round(avg_rr, 2),
        "avg_win_rr": round(avg_win_rr, 2),
        "avg_loss_rr": round(avg_loss_rr, 2),
        "avg_conf": round(avg_conf, 1),
        "avg_win_conf": round(avg_win_conf, 1),
        "avg_loss_conf": round(avg_loss_conf, 1),
        "best_setup": best_setup,
        "worst_setup": worst_setup,
        "regime_perf": regime_perf,
        "tf_perf": tf_perf,
        "strategy_perf": strategy_perf,
        "time_perf": time_perf,
        "discipline_score": discipline_score,
        "risk_score": risk_score,
        "entry_score": entry_score,
        "exit_score": exit_score,
        "overall_grade": overall,
        "observations": _generate_observations(win_rate, profit_factor, regime_perf, strategy_perf, best_setup),
        "next_week_forecast": _next_week_forecast(trades, executed),
        "optimization": _optimization_suggestions(win_rate, avg_conf, regime_perf, best_setup, worst_setup, disciplined_trades, disc_wr, undisc_wr, undisc_wr),
        "trend_trades": len(trend_regimes),
        "sideways_trades": len(sideways_regimes),
        "volatile_trades": len(volatile_regimes),
    }

def _generate_observations(win_rate, pf, regime_perf, strategy_perf, best_setup):
    obs = []
    if win_rate >= 65:
        obs.append(("success", "Consistent performance above 65% win rate"))
    elif win_rate >= 55:
        obs.append(("warning", "Win rate is decent but needs improvement"))
    else:
        obs.append(("danger", "Win rate below 55%, review trade selection"))

    if pf >= 2.0:
        obs.append(("success", "Profit factor strong, risk management working"))
    elif pf >= 1.5:
        obs.append(("warning", "Profit factor adequate but can improve"))
    else:
        obs.append(("danger", "Profit factor low, review risk-reward structure"))

    for reg, v in regime_perf.items():
        if v["trades"] >= 3:
            if v["win_rate"] >= 70:
                obs.append(("success", f"{reg.title()} regime accuracy at {v['win_rate']}%"))
            elif v["win_rate"] <= 40:
                obs.append(("danger", f"Sideways/volatile regime accuracy dropped to {v['win_rate']}%"))

    for s, v in strategy_perf.items():
        if v["trades"] >= 3 and v["win_rate"] >= 75:
            obs.append(("success", f"{s.replace('_',' ').title()} strategy best performer"))
        elif v["trades"] >= 3 and v["win_rate"] <= 45:
            obs.append(("warning", f"{s.replace('_',' ').title()} strategy underperforming"))

    if best_setup:
        obs.append(("success", f"Best setup: {best_setup['regime']} + {best_setup['tf']}"))

    return obs

def _next_week_forecast(trades, executed):
    recent = executed[-20:] if len(executed) > 20 else executed
    regimes = [t.get("regime") for t in recent if t.get("regime")]
    if not regimes:
        return {"regime": "unknown", "strategy": "unknown", "confidence": "medium", "risk": "medium"}
    last_regime = regimes[-1] if regimes else "unknown"
    trending_count = sum(1 for r in regimes if r in ("trending_up", "trending_down"))
    sideways_count = sum(1 for r in regimes if r == "sideways")
    volatile_count = sum(1 for r in regimes if r == "volatile")
    total_r = len(regimes)
    if trending_count / total_r >= 0.6:
        forecast_regime = "trending"
        strat = "trend_following"
        risk = "low"
    elif volatile_count / total_r >= 0.4:
        forecast_regime = "volatile"
        strat = "breakout"
        risk = "high"
    elif sideways_count / total_r >= 0.5:
        forecast_regime = "sideways"
        strat = "mean_reversion"
        risk = "medium"
    else:
        forecast_regime = last_regime
        strat = "trend_following" if last_regime in ("trending_up", "trending_down") else "mean_reversion"
        risk = "medium"
    recent_wr = sum(1 for t in recent if t["status"] == "correct") / len(recent) * 100 if recent else 50
    conf_level = "high" if recent_wr >= 65 else ("medium" if recent_wr >= 50 else "low")
    return {"regime": forecast_regime, "strategy": strat, "confidence": conf_level, "risk": risk}

def _optimization_suggestions(win_rate, avg_conf, regime_perf, best_setup, worst_setup, disciplined_trades, disc_wr, undisc_wr, _):
    suggestions = []
    if win_rate < 60:
        suggestions.append("Increase confidence threshold to 85% for Quality mode")
    if avg_conf < 75:
        suggestions.append("ML confidence low, consider retraining model")
    for reg, v in regime_perf.items():
        if v["trades"] >= 3 and v["win_rate"] < 40:
            suggestions.append(f"Disable trades during {reg} regime")
    if best_setup:
        suggestions.append(f"Prioritize {best_setup['regime']} + {best_setup['tf']} setups")
    if disciplined_trades and disc_wr > undisc_wr:
        suggestions.append("Stick to Quality mode, skip low-confidence trades")
    return suggestions

def format_coach_report(r):
    if r is None:
        return "No trades found in this period."
    lines = ["", f"  AI COACH REPORT - Week {r['week_number']}", f"  {r['period']}",
             f"  {'='*44}", "",
             f"  Net P&L          {'+' if r['pnl'] > 0 else ''}{r['pnl']}%",
             f"  Win Rate         {r['win_rate']}% ({r['wins']}W | {r['losses']}L)",
             f"  Profit Factor    {r['profit_factor']}",
             f"  Max Drawdown     {r['max_drawdown']}%",
             f"  Avg RR           {r['avg_rr']}",
             f"  Avg Conf (Win)   {r['avg_win_conf']}%",
             f"  Avg Conf (Loss)  {r['avg_loss_conf']}%",
             f"  {'='*44}"]
    if r["best_setup"]:
        bs = r["best_setup"]
        lines += ["", f"  BEST SETUP", f"  {'='*22}",
                   f"  Regime   : {bs['regime'].title()}",
                   f"  Timeframe: {bs['tf'].title()}", f"  Trades   : {bs['trades']}",
                   f"  Win Rate : {bs['win_rate']}%", ""]
    if r["worst_setup"]:
        ws = r["worst_setup"]
        lines += [f"  WORST SETUP", f"  {'='*22}",
                   f"  Regime : {ws['regime'].title()}",
                   f"  Time   : {ws['time']}:00",
                   f"  Losses : {ws['losses']}/{ws['total_losses']}", ""]
    lines += [f"  AI OBSERVATIONS", f"  {'='*22}"]
    for kind, msg in r.get("observations", []):
        icon = "[+]" if kind == "success" else ("[!]" if kind == "warning" else "[-]")
        lines.append(f"  {icon} {msg}")
    lines.append("")
    if r.get("time_perf"):
        best_time = max(r["time_perf"], key=lambda h: r["time_perf"][h]["win_rate"])
        lines += [f"  BEST TRADING TIME", f"  {'='*22}", f"  {best_time}",
                   f"  Win Rate : {r['time_perf'][best_time]['win_rate']}%", ""]
    lines += [f"  AVOID", f"  {'='*22}"]
    if r.get("time_perf"):
        worst_time = min(r["time_perf"], key=lambda h: r["time_perf"][h]["win_rate"])
        lines.append(f"  {worst_time}")
    if r.get("worst_setup"):
        lines.append(f"  {r['worst_setup']['regime'].title()} Regime")
    lines.append("")
    lines += [f"  REGIME PERFORMANCE", f"  {'='*22}"]
    for reg, v in sorted(r.get("regime_perf", {}).items(), key=lambda x: x[1]["win_rate"], reverse=True):
        mrk = "+" if v["win_rate"] >= 70 else ("~" if v["win_rate"] >= 50 else "-")
        lines.append(f"  {mrk} {reg.title():12s} {v['win_rate']}% ({v['trades']} trades)")
    lines.append("")
    lines += [f"  STRATEGY PERFORMANCE", f"  {'='*22}"]
    for s, v in sorted(r.get("strategy_perf", {}).items(), key=lambda x: x[1]["win_rate"], reverse=True):
        mrk = "+" if v["win_rate"] >= 70 else ("~" if v["win_rate"] >= 50 else "-")
        label = s.replace("_", " ").title()
        lines.append(f"  {mrk} {label:16s} {v['trades']} trades | WR: {v['win_rate']}% | P&L: {v['pnl']:+.1f}%")
    lines.append("")
    opt = r.get("optimization", [])
    if opt:
        lines += [f"  AI OPTIMIZATION", f"  {'='*22}"]
        for o in opt:
            lines.append(f"  * {o}")
        lines.append("")
    fcast = r.get("next_week_forecast", {})
    if fcast:
        lines += [f"  NEXT WEEK FORECAST", f"  {'='*22}",
                   f"  Expected Regime      : {fcast.get('regime', 'N/A').title()}",
                   f"  Recommended Strategy : {fcast.get('strategy', 'N/A').replace('_', ' ').title()}",
                   f"  Expected Confidence  : {fcast.get('confidence', 'N/A').title()}",
                   f"  Risk Level           : {fcast.get('risk', 'N/A').title()}", ""]
    lines += [f"  AI SCORE", f"  {'='*22}",
               f"  Discipline    {r['discipline_score']:5.1f}/10",
               f"  Risk Control  {r['risk_score']:5.1f}/10",
               f"  Entry Quality {r['entry_score']:5.1f}/10",
               f"  Exit Quality  {r['exit_score']:5.1f}/10",
               "", f"  Overall Grade", "",
               f"     {chr(65 + max(0, min(3, 3 - int(r['overall_grade'] // 2.5))))}"]
    return "\n".join(lines)

def coach_summary():
    r = weekly_report(1)
    return format_coach_report(r)

def get_mistakes():
    trades = load_trades(4)
    executed = _executed(trades)
    losses = _losses(trades)
    if not losses:
        return "No losses found. Great trading!"
    mistakes = defaultdict(int)
    for t in losses:
        regime = t.get("regime", "unknown")
        mistakes[f"Trading during {regime} regime"] += 1
        if t.get("tf_alignment") in ("bearish", "mixed") and t.get("direction") == "BUY":
            mistakes["Buying against bearish multi-TF"] += 1
        if t.get("tf_alignment") in ("bullish", "mixed") and t.get("direction") == "SELL":
            mistakes["Selling against bullish multi-TF"] += 1
        if (t.get("confidence", 0) or 0) < 80:
            mistakes["Low-confidence trades (<80%)"] += 1
        if t.get("rr_ratio", 0) or 0 < 1.5:
            mistakes["Poor risk-reward (<1.5 RR)"] += 1
    lines = ["", "  TOP MISTAKES (Last 4 Weeks)", f"  {'='*36}"]
    sorted_m = sorted(mistakes.items(), key=lambda x: x[1], reverse=True)[:5]
    for m, count in sorted_m:
        lines.append(f"  • {m} — {count}x")
    return "\n".join(lines)

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "mistakes":
        print(get_mistakes())
    else:
        print(coach_summary())
