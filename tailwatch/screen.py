"""Turn CoinGecko pool data and the onchain mint into findings with sources.

A finding is one checkable statement: what was seen, the number behind it, and where it came from.
The verdict is the worst level among the findings. Thresholds are constants so a reader can see them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .solana import MintAccount

# Tokens that are the "money" side of a pool, so the other side is the new token.
QUOTE_MINTS = {
    "So11111111111111111111111111111111111111112": "SOL",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
}

DEV_HOLDING_HIGH = 20.0     # % of supply held by the creator wallet
DEV_HOLDING_CAUTION = 5.0
TOP10_HIGH = 80.0           # % of supply held by the 10 largest holders
TOP10_CAUTION = 50.0
THIN_LIQUIDITY_USD = 5_000.0
LOW_GT_SCORE = 20.0
TRANSFER_FEE_HIGH_BPS = 1_000  # 10%
NO_SELLS_MIN_BUYS = 10

LEVELS = {"high": 3, "caution": 2, "info": 1, "ok": 0}
VERDICTS = {3: "HIGH RISK", 2: "CAUTION", 1: "NO RED FLAGS", 0: "NO RED FLAGS"}

SRC_POOLS = "CoinGecko /onchain/networks/solana/new_pools"
SRC_INFO = "CoinGecko /onchain/networks/solana/pools/{pool}/info"
SRC_RPC = "Solana RPC getAccountInfo"


@dataclass
class Finding:
    level: str
    code: str
    text: str
    source: str


@dataclass
class Screen:
    pool: str
    name: str
    dex: str
    token: str
    symbol: str
    created_at: str
    age_minutes: float
    price_usd: float
    reserve_usd: float
    fdv_usd: float
    buys_h1: int
    sells_h1: int
    volume_h24_usd: float
    verdict: str = "NO RED FLAGS"
    findings: list[Finding] = field(default_factory=list)

    def add(self, level: str, code: str, text: str, source: str) -> None:
        self.findings.append(Finding(level, code, text, source))

    def finish(self) -> "Screen":
        worst = max((LEVELS[f.level] for f in self.findings), default=0)
        self.verdict = VERDICTS[worst]
        self.findings.sort(key=lambda f: -LEVELS[f.level])
        return self

    def to_dict(self) -> dict:
        return asdict(self)


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _addr(rel: dict) -> str:
    """'solana_<address>' -> '<address>'"""
    ident = (rel or {}).get("data", {}).get("id", "")
    return ident.split("_", 1)[1] if "_" in ident else ident


def parse_new_pools(body: dict, now: datetime | None = None) -> list[Screen]:
    """Build a Screen (market fields only) for each pool in a new_pools response."""
    now = now or datetime.now(timezone.utc)
    symbols = {
        inc["id"].split("_", 1)[1]: inc["attributes"].get("symbol", "?")
        for inc in body.get("included", [])
        if inc.get("type") == "token"
    }
    out = []
    for item in body.get("data", []):
        a = item["attributes"]
        rel = item.get("relationships", {})
        base, quote = _addr(rel.get("base_token")), _addr(rel.get("quote_token"))
        token, price = base, _f(a.get("base_token_price_usd"))
        if base in QUOTE_MINTS and quote not in QUOTE_MINTS:
            token, price = quote, _f(a.get("quote_token_price_usd"))
        created = a.get("pool_created_at") or ""
        try:
            age = (now - datetime.fromisoformat(created.replace("Z", "+00:00"))).total_seconds() / 60
        except ValueError:
            age = -1.0
        tx_h1 = (a.get("transactions") or {}).get("h1") or {}
        out.append(
            Screen(
                pool=a["address"],
                name=a.get("name", "?"),
                dex=(rel.get("dex", {}).get("data") or {}).get("id", "?"),
                token=token,
                symbol=symbols.get(token, "?"),
                created_at=created,
                age_minutes=round(age, 1),
                price_usd=price,
                reserve_usd=_f(a.get("reserve_in_usd")),
                fdv_usd=_f(a.get("fdv_usd")),
                buys_h1=int(tx_h1.get("buys") or 0),
                sells_h1=int(tx_h1.get("sells") or 0),
                volume_h24_usd=_f((a.get("volume_usd") or {}).get("h24")),
            )
        )
    return out


def token_info(body: dict, token: str) -> dict | None:
    """Pick the attributes for one token out of a pool info response."""
    for item in body.get("data", []):
        if item.get("attributes", {}).get("address") == token:
            return item["attributes"]
    return None


def screen_market(s: Screen) -> None:
    if s.reserve_usd < THIN_LIQUIDITY_USD:
        s.add("caution", "thin_liquidity",
              f"Only ${s.reserve_usd:,.0f} of liquidity in the pool, so a small sale moves the price a lot.", SRC_POOLS)
    if s.buys_h1 >= NO_SELLS_MIN_BUYS and s.sells_h1 == 0:
        s.add("caution", "no_sells",
              f"{s.buys_h1} buys and 0 sells in the last hour. That pattern can mean holders can't sell.", SRC_POOLS)


def screen_info(s: Screen, info: dict | None) -> None:
    src = SRC_INFO.format(pool=s.pool[:4] + "…")
    if info is None:
        s.add("info", "no_info", "CoinGecko returned no safety data for this token (often because it is minutes old).", src)
        return
    if info.get("is_honeypot") == "yes":
        s.add("high", "honeypot", "CoinGecko flags this token as a honeypot: buyers may not be able to sell.", src)
    dev = info.get("developer_holding_percentage")
    if dev is not None:
        dev = _f(dev)
        if dev >= DEV_HOLDING_HIGH:
            s.add("high", "dev_holding", f"The creator wallet still holds {dev:.1f}% of the supply.", src)
        elif dev >= DEV_HOLDING_CAUTION:
            s.add("caution", "dev_holding", f"The creator wallet holds {dev:.1f}% of the supply.", src)
    top10 = ((info.get("holders") or {}).get("distribution_percentage") or {}).get("top_10")
    if top10 is not None:
        top10 = _f(top10)
        if top10 >= TOP10_HIGH:
            s.add("high", "top10", f"The 10 largest holders own {top10:.1f}% of the supply.", src)
        elif top10 >= TOP10_CAUTION:
            s.add("caution", "top10", f"The 10 largest holders own {top10:.1f}% of the supply.", src)
    score = info.get("gt_score")
    if score is not None and _f(score) < LOW_GT_SCORE:
        s.add("caution", "gt_score", f"GT Score is {_f(score):.1f} out of 100 (CoinGecko's trust score for the pool and token).", src)
    lp = info.get("launchpad_details") or {}
    if lp and not lp.get("completed"):
        pct = _f(lp.get("graduation_percentage"))
        s.add("caution", "bonding_curve", f"Still on the launchpad bonding curve, {pct:.0f}% of the way to graduating.", src)
    if info.get("is_nsfw"):
        s.add("info", "nsfw", "The token's name or symbol is flagged NSFW.", src)


def screen_chain(s: Screen, mint: MintAccount | None, info: dict | None, error: str = "") -> None:
    if mint is None:
        s.add("info", "rpc_unavailable", f"Could not read the mint from Solana ({error}); onchain checks skipped.", SRC_RPC)
        return
    src = f"{SRC_RPC} (slot {mint.slot:,})"
    if mint.mint_authority:
        s.add("high", "mint_authority",
              f"Mint authority is live ({mint.mint_authority[:4]}…): more tokens can be created at any time.", src)
    if mint.freeze_authority:
        s.add("high", "freeze_authority",
              f"Freeze authority is live ({mint.freeze_authority[:4]}…): holders' tokens can be frozen.", src)
    # Cross-check CoinGecko's answer against the chain. The chain wins.
    if info is not None:
        for field_name, onchain in (("mint_authority", mint.mint_authority), ("freeze_authority", mint.freeze_authority)):
            api = info.get(field_name)
            if api in ("yes", "no") and (api == "yes") != bool(onchain):
                s.add("info", "data_mismatch",
                      f"CoinGecko says {field_name.replace('_', ' ')} is '{api}', but the chain says "
                      f"{'set' if onchain else 'revoked'}. Using the chain.", src)
    ext = mint.extensions
    if "permanentDelegate" in ext and (ext["permanentDelegate"] or {}).get("delegate"):
        s.add("high", "permanent_delegate", "Token-2022 permanent delegate is set: one wallet can move or burn anyone's tokens.", src)
    if "nonTransferable" in ext:
        s.add("high", "non_transferable", "Token-2022 non-transferable: holders can't send or sell it.", src)
    state = (ext.get("defaultAccountState") or {}).get("accountState")
    if state == "frozen":
        s.add("high", "default_frozen", "Token-2022 default account state is frozen: new holders start frozen.", src)
    pausable = ext.get("pausableConfig")
    if pausable and pausable.get("authority"):
        s.add("high", "pausable", "Token-2022 pausable: transfers can be paused by one wallet.", src)
    fee = ext.get("transferFeeConfig")
    if fee:
        bps = max(int((fee.get(k) or {}).get("transferFeeBasisPoints", 0)) for k in ("newerTransferFee", "olderTransferFee"))
        if bps:
            level = "high" if bps >= TRANSFER_FEE_HIGH_BPS else "caution"
            s.add(level, "transfer_fee", f"Token-2022 transfer fee of {bps / 100:.2f}% on every transfer.", src)
        elif fee.get("transferFeeConfigAuthority"):
            s.add("caution", "transfer_fee_authority",
                  "Token-2022 transfer fee is 0% now, but one wallet can raise it later.", src)
    hook = ext.get("transferHook")
    if hook and hook.get("programId"):
        s.add("caution", "transfer_hook", "Token-2022 transfer hook: a separate program runs on every transfer and can block it.", src)
    elif hook and hook.get("authority"):
        s.add("caution", "transfer_hook_authority",
              "Token-2022 transfer hook is empty now, but one wallet can attach a program to every transfer later.", src)
    close = ext.get("mintCloseAuthority")
    if close and close.get("closeAuthority"):
        s.add("caution", "mint_close", "Token-2022 mint close authority is set.", src)
    if not mint.mint_authority and not mint.freeze_authority:
        s.add("ok", "authorities_revoked", "Mint and freeze authority are both revoked on chain.", src)
