"""Read a token mint straight from the Solana chain (JSON-RPC getAccountInfo)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field


class RpcError(RuntimeError):
    pass


@dataclass
class MintAccount:
    address: str
    program: str  # "spl-token" or "spl-token-2022"
    mint_authority: str | None
    freeze_authority: str | None
    supply: int
    decimals: int
    extensions: dict[str, dict] = field(default_factory=dict)
    slot: int = 0


@dataclass
class SolanaRpc:
    url: str
    calls: int = 0

    def _post(self, method: str, params: list) -> dict:
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        delay = 2.0
        for attempt in range(5):
            req = urllib.request.Request(
                self.url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "tailwatch/1.0"}
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                if err.code in (429, 500, 502, 503) and attempt < 4:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise RpcError(f"HTTP {err.code} from Solana RPC") from None
            except (urllib.error.URLError, TimeoutError) as err:
                if attempt < 4:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise RpcError(f"network error from Solana RPC: {err}") from None
            self.calls += 1
            if "error" in body:
                if body["error"].get("code") == 429 and attempt < 4:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise RpcError(str(body["error"].get("message", body["error"])))
            return body["result"]
        raise RpcError(f"gave up on {method}")

    def mint(self, address: str) -> MintAccount:
        result = self._post("getAccountInfo", [address, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        value = result.get("value")
        if not value:
            raise RpcError(f"no account at {address}")
        data = value.get("data")
        parsed = data.get("parsed") if isinstance(data, dict) else None
        if not parsed or parsed.get("type") != "mint":
            raise RpcError(f"{address} is not a token mint")
        info = parsed["info"]
        return MintAccount(
            address=address,
            program=data.get("program", "unknown"),
            mint_authority=info.get("mintAuthority"),
            freeze_authority=info.get("freezeAuthority"),
            supply=int(info.get("supply", 0)),
            decimals=int(info.get("decimals", 0)),
            extensions={e["extension"]: e.get("state", {}) for e in info.get("extensions", [])},
            slot=int(result.get("context", {}).get("slot", 0)),
        )
