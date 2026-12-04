# Tailwatch

**A Solana launch watchdog that grades its own calls.**

Thousands of new token pools open on Solana every day, and many are built to take buyers' money:
the creator can still mint more supply, freeze holders, or already owns most of it. Tailwatch is an
agent that watches new pools around the clock, checks each one against CoinGecko's onchain safety
data *and* against the Solana chain itself, posts a short risk brief to Discord with a source on
every line, and comes back 24 hours later to grade whether its own warnings were right.

Built for the [Long Tail hackathon](https://superteam.fun/earn/hackathon/long-tail) (AI Agents track),
1 to 15 December 2026. Everything in this repo was written from 3 December.

> Not financial advice. Tailwatch reports risk signals; it never buys, sells or touches a wallet.

## What it does

1. **Finds new pools.** Every 15 minutes it pulls the newest Solana pools from CoinGecko and skips
   dust pools under a liquidity floor and pools it has already seen.
2. **Screens each one.** For the new token in each pool it checks:
   - CoinGecko safety data: honeypot flag, how much the creator wallet holds, top-10 holder share,
     GT Score, whether the token is still on a launchpad bonding curve.
   - Market data: thin liquidity, and lots of buys with zero sells (a sign holders may not be able to sell).
   - **The mint account on the Solana chain:** live mint or freeze authority, and dangerous Token-2022
     extensions (permanent delegate, non-transferable, frozen by default, pausable, transfer fees and
     transfer hooks, including ones that are empty now but can be switched on later).
3. **Cross-checks the API against the chain.** If CoinGecko and the chain disagree about an authority,
   the chain wins and the brief says so.
4. **Posts a brief.** A verdict per pool (HIGH RISK, CAUTION or NO RED FLAGS) with every finding and
   where it came from, to Discord and to a Markdown file.
5. **Grades itself.** A day later it fetches the same pools again and records whether each one
   collapsed (price or liquidity down 80% or more, or the pool gone). The scorecard shows how often
   pools it flagged collapsed, next to how often the pools it cleared did.

### Grounded by construction

Every number in a brief comes from a CoinGecko response or a Solana RPC read, and every finding names
its source. If you give it an Anthropic key, a model writes the brief's opening paragraph, but its
text is only used if **every number in it already appears in the evidence**. One invented number and
the paragraph is thrown away for a plain template, and the brief says why.

## Quick start

Needs Python 3.10 or newer. There's nothing to install: it uses only the standard library.

```bash
git clone https://github.com/25thplaymaking/tailwatch.git
cd tailwatch
cp .env.example .env        # add your CoinGecko key and, optionally, a Discord webhook
python -m tailwatch scan --dry-run
```

With no CoinGecko key it falls back to the keyless GeckoTerminal API, so you can try it straight
away (slowly). `--dry-run` saves the brief and the Discord message to `data/briefs/` instead of posting.

| Command | What it does |
| --- | --- |
| `python -m tailwatch scan` | Screen the newest pools once and post the brief |
| `python -m tailwatch grade` | Grade calls older than 24 h and post the scorecard |
| `python -m tailwatch run --every 15` | Run on its own: scan every 15 minutes, grade every hour |
| `python -m tailwatch stats` | Print the track record so far |
| `python -m unittest discover tests` | Offline tests |

Settings live in `.env`; [`.env.example`](.env.example) explains each one.

## How CoinGecko API is used

All market and token-safety data comes from CoinGecko's onchain API (Solana network id `solana`):

| Endpoint | Used for |
| --- | --- |
| `/onchain/networks/solana/new_pools` | Finding pools minutes after they open: price, liquidity, FDV, buy and sell counts, DEX |
| `/onchain/networks/solana/pools/{pool}/info` | Token safety: honeypot flag, creator holding %, top-10 holder share, GT Score, mint and freeze authority, launchpad status, NSFW flag |
| `/onchain/networks/solana/pools/multi/{pools}` | Re-pricing up to 30 earlier calls in one request when grading them |

A scan of 8 pools costs 9 calls. Grading costs 1 call per 30 pools. CoinGecko data is attributed in
every brief and every Discord message, and each pool links to its GeckoTerminal page.

## How Solana is used

For each new token, Tailwatch reads the **mint account directly from Solana** with the
`getAccountInfo` JSON-RPC method (jsonParsed). That gives it:

- the mint authority and freeze authority as they are on chain right now;
- whether the token uses the Token-2022 program and which extensions it has turned on;
- the slot it read, which is cited in the brief.

This is an independent check, not a copy of the API: the brief shows a mismatch whenever CoinGecko's
answer and the chain's differ, and the chain's answer decides the verdict. Token-2022 risks such as a
permanent delegate (one wallet can move anyone's tokens) or a transfer fee that one wallet can raise
later are only visible this way.

## Track record

Once it has run for a day, `python -m tailwatch stats` (and every scorecard) shows lines like:

```
Track record over 312 graded calls (40 still waiting):
- HIGH RISK: ...
- CAUTION: ...
- NO RED FLAGS: ...
```

The comparison that matters is between the rows: if pools it flagged collapse much more often than
pools it cleared, its flags carry signal. The numbers in the demo come from the live run, not from a
backtest.

## Design notes

- **One process, one SQLite file.** The agent only needs to remember what it said and when, so it can grade it.
- **Rules, not a black box.** Thresholds are named constants at the top of [`tailwatch/screen.py`](tailwatch/screen.py).
- **No wallet, no trading.** Reading is enough to be useful, and it keeps the agent safe to leave running.
- Decision record: [`docs/decisions.md`](docs/decisions.md).

## Attribution

Market and onchain data: [Powered by CoinGecko API](https://www.coingecko.com/en/api), on-chain data
by [GeckoTerminal](https://www.geckoterminal.com). Mint checks are read from Solana mainnet.

## License

MIT
