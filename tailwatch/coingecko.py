"""CoinGecko onchain API client (Pro, Demo, or keyless GeckoTerminal for local testing).

Every request is logged in `calls`, so each finding can say which endpoint it came from.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

ROOTS = {
    "pro": "https://pro-api.coingecko.com/api/v3/onchain",
    "demo": "https://api.coingecko.com/api/v3/onchain",
    # GeckoTerminal is CoinGecko's onchain product; its public API serves the same data
    # without a key, at a low rate limit. Use it only to try the agent out.
    "public": "https://api.geckoterminal.com/api/v2",
}
HEADERS = {"pro": "x-cg-pro-api-key", "demo": "x-cg-demo-api-key"}
MIN_GAP_SECONDS = {"pro": 0.15, "demo": 2.1, "public": 2.6}
NETWORK = "solana"


class ApiError(RuntimeError):
    pass


@dataclass
class CoinGecko:
    plan: str
    key: str = ""
    calls: list[dict] = field(default_factory=list)
    _last: float = 0.0

    def get(self, path: str, params: dict | None = None) -> dict:
        """GET an onchain path such as /networks/solana/new_pools. Retries 429 and 5xx."""
        url = ROOTS[self.plan] + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"Accept": "application/json", "User-Agent": "tailwatch/1.0"}
        if self.plan in HEADERS:
            headers[HEADERS[self.plan]] = self.key
        delay = 3.0
        for attempt in range(5):
            wait = MIN_GAP_SECONDS[self.plan] - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                self.calls.append({"endpoint": "/onchain" + path, "at": time.time(), "status": 200})
                return body
            except urllib.error.HTTPError as err:
                self.calls.append({"endpoint": "/onchain" + path, "at": time.time(), "status": err.code})
                if err.code == 404:
                    raise ApiError(f"404 for {path}") from None
                if err.code in (429, 500, 502, 503, 504) and attempt < 4:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise ApiError(f"HTTP {err.code} for {path}") from None
            except (urllib.error.URLError, TimeoutError) as err:
                if attempt < 4:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise ApiError(f"network error for {path}: {err}") from None
        raise ApiError(f"gave up on {path}")

    # Endpoints the agent uses ------------------------------------------------

    def new_pools(self, page: int = 1) -> dict:
        return self.get(f"/networks/{NETWORK}/new_pools", {"include": "base_token,quote_token,dex", "page": page})

    def pool_info(self, pool: str) -> dict:
        """Token safety data for a pool's tokens: authorities, honeypot flag, holders, GT Score."""
        return self.get(f"/networks/{NETWORK}/pools/{pool}/info")

    def pools_multi(self, pools: list[str]) -> dict:
        """Market data for up to 30 pools in one call, used when grading old calls."""
        return self.get(f"/networks/{NETWORK}/pools/multi/{','.join(pools)}")


def pool_url(pool: str) -> str:
    return f"https://www.geckoterminal.com/{NETWORK}/pools/{pool}"
