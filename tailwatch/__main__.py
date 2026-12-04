"""Command line: python -m tailwatch scan | grade | run | stats"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone

from . import brief, config, discord, screen
from .coingecko import ApiError, CoinGecko
from .solana import RpcError, SolanaRpc
from .store import Store


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _deliver(cfg: config.Settings, kind: str, markdown: str, payloads: list[dict], dry_run: bool) -> None:
    out = cfg.data_dir / "briefs"
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"{_stamp()}-{kind}"
    stem.with_suffix(".md").write_text(markdown, encoding="utf-8", newline="\n")
    if cfg.discord_webhook and not dry_run:
        discord.post(cfg.discord_webhook, payloads)
        print(f"Posted to Discord ({len(payloads)} message(s)). Brief saved to {stem}.md")
    else:
        stem.with_suffix(".discord.json").write_text(json.dumps(payloads, indent=1), encoding="utf-8")
        why = "dry run" if dry_run else "no DISCORD_WEBHOOK_URL set"
        print(f"Not posted ({why}). Brief saved to {stem}.md, Discord payload to {stem}.discord.json")


def cmd_scan(cfg: config.Settings, store: Store, limit: int, dry_run: bool) -> None:
    cg, rpc = CoinGecko(cfg.coingecko_plan, cfg.coingecko_key), SolanaRpc(cfg.solana_rpc)
    pools = screen.parse_new_pools(cg.new_pools())
    fresh = [p for p in pools if not store.seen(p.pool) and p.dex not in cfg.exclude_dexes]
    picked = [p for p in fresh if p.reserve_usd >= cfg.min_liquidity_usd][:limit]
    skipped = len([p for p in fresh if p.reserve_usd < cfg.min_liquidity_usd])
    excluded = f", {len(cfg.exclude_dexes)} exchange(s) excluded" if cfg.exclude_dexes else ""
    print(f"{len(pools)} new pools from CoinGecko, {len(fresh)} not seen before{excluded}, "
          f"{skipped} under ${cfg.min_liquidity_usd:,.0f} liquidity, screening {len(picked)}.")
    results = []
    for s in picked:
        try:
            info = screen.token_info(cg.pool_info(s.pool), s.token)
        except ApiError:
            info = None
        try:
            mint, err = rpc.mint(s.token), ""
        except RpcError as e:
            mint, err = None, str(e)
        screen.screen_market(s)
        screen.screen_info(s, info)
        screen.screen_chain(s, mint, info, err)
        s.finish()
        store.record(s.to_dict())
        results.append(s.to_dict())
        print(f"  {s.symbol:<12} {s.verdict:<13} {s.pool}")
    summary, how = brief.model_summary(results, skipped, cfg.anthropic_key, cfg.anthropic_model)
    ok_calls = sum(1 for c in cg.calls if c["status"] == 200)
    markdown = brief.scan_markdown(results, summary, how, ok_calls, rpc.calls)
    if results:
        _deliver(cfg, "scan", markdown, discord.scan_payloads(results, summary, how), dry_run)
    print("\n" + markdown)


def _side(pool_attrs: dict, rel: dict, token: str) -> float | None:
    base = (rel.get("base_token", {}).get("data") or {}).get("id", "").split("_", 1)[-1]
    key = "base_token_price_usd" if base == token else "quote_token_price_usd"
    try:
        return float(pool_attrs.get(key))
    except (TypeError, ValueError):
        return None


def cmd_grade(cfg: config.Settings, store: Store, hours: float, dry_run: bool) -> None:
    cg = CoinGecko(cfg.coingecko_plan, cfg.coingecko_key)
    results = []
    for _ in range(20):  # up to 600 calls per run, 30 per CoinGecko request
        due = store.due_for_grading(hours)
        if not due:
            break
        body = cg.pools_multi([c["pool"] for c in due])
        live = {item["attributes"]["address"]: item for item in body.get("data", [])}
        for call in due:
            item = live.get(call["pool"])
            if item:
                a = item["attributes"]
                price = _side(a, item.get("relationships", {}), call["token"])
                reserve = float(a.get("reserve_in_usd") or 0)
            else:
                price = reserve = None
            results.append(store.grade(call, price, reserve))
    if not results:
        print(f"Nothing to grade: no calls older than {hours:g} h are waiting.")
        print("\n".join(brief.track_lines(store.track_record())))
        return
    markdown = brief.grade_markdown(results, store.track_record())
    _deliver(cfg, "grade", markdown, discord.text_payload(markdown), dry_run)
    print("\n" + markdown)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="tailwatch", description="Solana launch watchdog that grades its own calls.")
    ap.add_argument("--env", help="path to a .env file (default: ./.env)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan", help="screen the newest Solana pools once")
    p.add_argument("--limit", type=int)
    p.add_argument("--dry-run", action="store_true", help="save the Discord payload instead of posting it")
    g = sub.add_parser("grade", help="grade calls older than --hours against live data")
    g.add_argument("--hours", type=float)
    g.add_argument("--dry-run", action="store_true")
    r = sub.add_parser("run", help="scan on a schedule and grade once an hour")
    r.add_argument("--every", type=float, default=15, help="minutes between scans (default 15)")
    sub.add_parser("stats", help="print the track record")
    args = ap.parse_args(argv)

    cfg = config.load(args.env)
    store = Store(cfg.data_dir / "tailwatch.db")
    if cfg.coingecko_plan == "public":
        print("No COINGECKO_API_KEY: using the keyless GeckoTerminal API (slow, for trying it out only).")

    if args.cmd == "scan":
        cmd_scan(cfg, store, args.limit or cfg.scan_limit, args.dry_run)
    elif args.cmd == "grade":
        cmd_grade(cfg, store, cfg.grade_after_hours if args.hours is None else args.hours, args.dry_run)
    elif args.cmd == "stats":
        print("\n".join(brief.track_lines(store.track_record())))
    elif args.cmd == "run":
        last_grade = 0.0
        while True:
            try:
                cmd_scan(cfg, store, cfg.scan_limit, False)
                if time.time() - last_grade >= 3600:
                    cmd_grade(cfg, store, cfg.grade_after_hours, False)
                    last_grade = time.time()
            except (ApiError, RpcError, RuntimeError) as err:
                print(f"Run failed, will retry next cycle: {err}", file=sys.stderr)
            time.sleep(args.every * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
