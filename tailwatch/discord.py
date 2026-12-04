"""Post briefs to a Discord channel through a webhook (no bot account needed)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .brief import ATTRIBUTION, age_text
from .coingecko import pool_url

COLORS = {"HIGH RISK": 0xD64545, "CAUTION": 0xE0A526, "NO RED FLAGS": 0x3FA66B}
MARK = {"high": "**HIGH**", "caution": "**CAUTION**", "info": "info", "ok": "ok"}


def scan_payloads(screens: list[dict], summary: str, summary_how: str) -> list[dict]:
    embeds = []
    for s in screens:
        rows = [f"{MARK[f['level']]} {f['text']}" for f in s["findings"]]
        sources = sorted({f["source"] for f in s["findings"]})
        embeds.append({
            "title": f"{s['symbol']} · {s['verdict']}",
            "url": pool_url(s["pool"]),
            "color": COLORS[s["verdict"]],
            "description": "\n".join(rows)[:3500] + "\n\n_Sources: " + "; ".join(sources) + "_",
            "fields": [
                {"name": "Age", "value": age_text(s["age_minutes"]).removesuffix(" old"), "inline": True},
                {"name": "Liquidity", "value": f"${s['reserve_usd']:,.0f}", "inline": True},
                {"name": "FDV", "value": f"${s['fdv_usd']:,.0f}", "inline": True},
            ],
            "footer": {"text": ATTRIBUTION},
        })
    head = f"**Tailwatch: new Solana pools**\n{summary}\n-# Summary: {summary_how}"[:2000]
    # Discord allows 10 embeds and 6,000 embed characters per message.
    messages, batch, size = [], [], 0
    for e in embeds:
        n = _embed_size(e)
        if batch and (len(batch) == 10 or size + n > 5_800):
            messages.append(batch)
            batch, size = [], 0
        batch.append(e)
        size += n
    if batch:
        messages.append(batch)
    if not messages:
        return [{"content": head}]
    return [{"content": head if i == 0 else None, "embeds": b} for i, b in enumerate(messages)]


def _embed_size(e: dict) -> int:
    return (len(e.get("title", "")) + len(e.get("description", "")) + len(e.get("footer", {}).get("text", ""))
            + sum(len(f["name"]) + len(f["value"]) for f in e.get("fields", [])))


def text_payload(markdown: str) -> list[dict]:
    """Split a Markdown message into Discord-sized pieces."""
    chunks, current = [], ""
    for line in markdown.splitlines():
        if len(current) + len(line) + 1 > 1900:
            chunks.append(current)
            current = ""
        current += line + "\n"
    if current.strip():
        chunks.append(current)
    return [{"content": c} for c in chunks]


def post(webhook: str, payloads: list[dict]) -> None:
    for payload in payloads:
        body = json.dumps({k: v for k, v in payload.items() if v is not None}).encode()
        for attempt in range(4):
            req = urllib.request.Request(
                webhook + ("&" if "?" in webhook else "?") + "wait=true", data=body,
                headers={"Content-Type": "application/json", "User-Agent": "tailwatch/1.0"},
            )
            try:
                urllib.request.urlopen(req, timeout=30).close()
                break
            except urllib.error.HTTPError as err:
                if err.code == 429 and attempt < 3:
                    retry = json.loads(err.read() or b"{}").get("retry_after", 2)
                    time.sleep(float(retry) + 0.5)
                    continue
                raise RuntimeError(f"Discord webhook returned HTTP {err.code}") from None
        time.sleep(1)
