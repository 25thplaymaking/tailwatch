# Decision record

Written 2026-12-03, before the first line of code.

## Requirements (from the Long Tail AI Agents track page)

- A working agent built from 1 Dec 2026 that does real work on its own with live CoinGecko data.
- CoinGecko API data is core to the product, not a mention.
- Meaningful Solana use (onchain data, wallets, payments or programs).
- Answers grounded in data: every number traceable, nothing invented.
- Public GitHub repo, README with setup steps, `.env.example` with no real keys,
  "How CoinGecko API is used", "How Solana is used", 2 to 4 screenshots.
- CoinGecko attribution wherever its data is shown.
- Demo video of up to 3 minutes.
- Deadline 15 Dec 2026, 23:59 UTC.

## Minimum components

- `coingecko.py`: one HTTP client for the onchain endpoints (Pro, Demo or keyless GeckoTerminal), logging every call so findings can cite it.
- `solana.py`: one JSON-RPC call (`getAccountInfo`, jsonParsed) to read each mint straight from the chain.
- `screen.py`: rules that turn the data into findings, each with its source.
- `store.py`: SQLite, because the agent grades its own calls 24 hours later and needs to remember them.
- `brief.py` and `discord.py`: the output a person reads (Markdown file and a Discord webhook post).
- Python standard library only, so there's nothing to install.

## Rejected / needs clarification

- No trading or wallet signing. The agent reads and reports; it never moves funds.
- No web UI. The track allows a repo link for agents; Discord is the interface.
- No LLM requirement. A model can write a one-paragraph summary, but only if every number it
  writes matches the evidence; otherwise the template summary is used.

## Primary risks

- Keyless GeckoTerminal is rate limited (dev only); the judged build uses the Analyst key.
- Public Solana RPC throttles heavy calls, so only `getAccountInfo` is used.
- Overlap with the kit's Trading screener recipe. Differences: brand-new pools only, an independent
  onchain check that can contradict the API, and a self-graded track record.

## Summary

A Solana launch watchdog: it screens brand-new pools with CoinGecko onchain data, checks each mint
on the chain itself, posts a cited risk brief to Discord, and comes back a day later to grade
whether its own flags were right.
