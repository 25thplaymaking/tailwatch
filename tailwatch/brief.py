"""Write the brief a person reads, and keep any model-written text honest.

The summary is a template by default. With ANTHROPIC_API_KEY set, a model writes it instead, but
every number in the model's text must already be in the evidence. If one isn't, the model's text
is thrown away and the template is used, and the brief says so.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone

from .coingecko import pool_url

ATTRIBUTION = "Powered by CoinGecko API (on-chain data by GeckoTerminal) · Mint checks read from Solana · Not financial advice"
NUMBER = re.compile(r"(?<![\w.])-?\$?\d[\d,]*(?:\.\d+)?%?")


def age_text(minutes: float) -> str:
    if minutes < 0:
        return "age unknown"
    if minutes < 1:
        return "under 1 min old"
    if minutes < 120:
        return f"{minutes:.0f} min old"
    return f"{minutes / 60:.1f} h old"


def _numbers(text: str) -> list[float]:
    out = []
    for raw in NUMBER.findall(text):
        cleaned = raw.replace("$", "").replace(",", "").replace("%", "")
        try:
            out.append(float(cleaned))
        except ValueError:
            pass
    return out


def evidence(screens: list[dict], skipped: int) -> dict:
    counts = Counter(s["verdict"] for s in screens)
    return {
        "pools_screened": len(screens),
        "pools_skipped_below_liquidity_floor": skipped,
        "verdict_counts": dict(counts),
        "pools": [
            {
                "symbol": s["symbol"], "verdict": s["verdict"], "age_minutes": s["age_minutes"],
                "liquidity_usd": round(s["reserve_usd"]), "fdv_usd": round(s["fdv_usd"]),
                "findings": [f["text"] for f in s["findings"] if f["level"] != "ok"],
            }
            for s in screens
        ],
    }


def template_summary(screens: list[dict], skipped: int) -> str:
    if not screens:
        return f"No new pools passed the liquidity floor this run ({skipped} skipped)."
    counts = Counter(s["verdict"] for s in screens)
    parts = [f"{counts[v]} {v.lower()}" for v in ("HIGH RISK", "CAUTION", "NO RED FLAGS") if counts[v]]
    codes = Counter(f["code"] for s in screens for f in s["findings"] if f["level"] == "high")
    common = ""
    if codes:
        code, n = codes.most_common(1)[0]
        common = f" The most common red flag was {code.replace('_', ' ')} ({n} of {len(screens)} pools)."
    return f"Screened {len(screens)} new Solana pools: {', '.join(parts)}.{common}"


def grounded(text: str, ev: dict) -> tuple[bool, list[str]]:
    """True if every number in `text` appears in the evidence (within 0.5%)."""
    allowed = _numbers(json.dumps(ev))
    bad = []
    for n in _numbers(text):
        if not any(abs(n - a) <= max(0.005 * abs(a), 0.05) for a in allowed):
            bad.append(f"{n:g}")
    return not bad, bad


def model_summary(screens: list[dict], skipped: int, key: str, model: str) -> tuple[str, str]:
    """Return (summary, how it was made)."""
    ev = evidence(screens, skipped)
    if not key or not screens:
        return template_summary(screens, skipped), "template"
    prompt = (
        "You write the opening paragraph of a risk brief about brand-new Solana token pools for a Discord channel. "
        "Use only the JSON evidence below. Every number you write must appear in it. Plain English, at most "
        "3 sentences, no advice to buy or sell, no hype, no emoji.\n\nEVIDENCE:\n" + json.dumps(ev, indent=1)
    )
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        # Thinking off: a 3-sentence summary doesn't need it, and on by default it can use the
        # whole token budget before writing any text.
        data=json.dumps({"model": model, "max_tokens": 1000, "thinking": {"type": "disabled"},
                         "messages": [{"role": "user", "content": prompt}]}).encode(),
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text").strip()
    except (urllib.error.URLError, TimeoutError, ValueError) as err:
        return template_summary(screens, skipped), f"template (model call failed: {err})"
    if not text or body.get("stop_reason") != "end_turn":
        return template_summary(screens, skipped), f"template (model gave no complete answer: {body.get('stop_reason')})"
    ok, bad = grounded(text, ev)
    if not ok:
        return template_summary(screens, skipped), f"template (model text rejected: numbers {', '.join(bad)} not in the evidence)"
    return text, f"{model}, every number checked against the evidence"


def scan_markdown(screens: list[dict], summary: str, summary_how: str, calls: int, rpc_calls: int) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# Tailwatch brief, {now}", "", summary, "", f"_Summary: {summary_how}. "
             f"{calls} CoinGecko calls, {rpc_calls} Solana RPC reads._", ""]
    for s in screens:
        lines += [
            f"## {s['symbol']} ({s['name']}): {s['verdict']}",
            f"[Pool on GeckoTerminal]({pool_url(s['pool'])}) · {s['dex']} · {age_text(s['age_minutes'])} · "
            f"liquidity ${s['reserve_usd']:,.0f} · FDV ${s['fdv_usd']:,.0f}",
            "",
        ]
        lines += [f"- **{f['level'].upper()}** {f['text']} _({f['source']})_" for f in s["findings"]]
        lines.append("")
    lines += ["---", ATTRIBUTION, ""]
    return "\n".join(lines)


def grade_markdown(results: list[dict], record: dict) -> str:
    lines = ["# Tailwatch scorecard", ""]
    collapsed = sum(r["collapsed"] for r in results)
    lines += [f"Graded {len(results)} calls this run; {collapsed} of those pools collapsed.", ""]
    # Flagged pools first, then the rest; cap the list so a Discord post stays short.
    shown = sorted(results, key=lambda r: (r["verdict"] != "HIGH RISK", not r["collapsed"]))[:15]
    for r in shown:
        outcome = "collapsed" if r["collapsed"] else "still standing"
        extra = f" ({r['note']})" if r["note"] else (
            f": price {r['price_change_pct']:+.0f}%, liquidity {r['reserve_change_pct']:+.0f}%")
        lines.append(f"- {r['symbol']}: called **{r['verdict']}**, {r['hours']:.0f} h later {outcome}{extra}")
    if len(results) > len(shown):
        lines.append(f"- and {len(results) - len(shown)} more")
    lines += ["", *track_lines(record), "", "---", ATTRIBUTION, ""]
    return "\n".join(lines)


def track_lines(record: dict) -> list[str]:
    if not record["graded"]:
        return [f"No calls graded yet ({record['pending']} waiting)."]
    out = [f"Track record over {record['graded']} graded calls ({record['pending']} still waiting):"]
    for verdict in ("HIGH RISK", "CAUTION", "NO RED FLAGS"):
        v = record["by_verdict"].get(verdict)
        if v:
            rate = 100 * v["collapsed"] / v["graded"]
            out.append(f"- {verdict}: {v['collapsed']} of {v['graded']} collapsed ({rate:.0f}%)")
    return out
