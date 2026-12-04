"""Offline tests: python -m unittest discover tests"""

import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tailwatch import brief, discord, screen
from tailwatch.solana import MintAccount
from tailwatch.store import Store

SOL = "So11111111111111111111111111111111111111112"
NOW = datetime(2026, 12, 4, 3, 30, tzinfo=timezone.utc)


def pools_body(base, quote, reserve="12000", buys=3, sells=1):
    return {
        "data": [{
            "attributes": {
                "address": "POOL1", "name": "NEW / SOL", "pool_created_at": "2026-12-04T03:20:00Z",
                "base_token_price_usd": "0.5", "quote_token_price_usd": "140", "reserve_in_usd": reserve,
                "fdv_usd": "90000", "transactions": {"h1": {"buys": buys, "sells": sells}},
                "volume_usd": {"h24": "5000"},
            },
            "relationships": {
                "base_token": {"data": {"id": f"solana_{base}"}},
                "quote_token": {"data": {"id": f"solana_{quote}"}},
                "dex": {"data": {"id": "pumpswap"}},
            },
        }],
        "included": [
            {"id": "solana_TOKEN1", "type": "token", "attributes": {"symbol": "NEW"}},
            {"id": f"solana_{SOL}", "type": "token", "attributes": {"symbol": "SOL"}},
        ],
    }


def mint(**kw):
    base = dict(address="TOKEN1", program="spl-token", mint_authority=None, freeze_authority=None,
                supply=10**15, decimals=6, extensions={}, slot=100)
    base.update(kw)
    return MintAccount(**base)


def codes(s):
    return {f.code for f in s.findings}


class ParseTests(unittest.TestCase):
    def test_new_token_side_is_picked_when_sol_is_base(self):
        s = screen.parse_new_pools(pools_body(SOL, "TOKEN1"), NOW)[0]
        self.assertEqual(s.token, "TOKEN1")
        self.assertEqual(s.symbol, "NEW")
        self.assertEqual(s.price_usd, 140.0)
        self.assertAlmostEqual(s.age_minutes, 10.0)

    def test_market_rules(self):
        s = screen.parse_new_pools(pools_body("TOKEN1", SOL, reserve="900", buys=25, sells=0), NOW)[0]
        screen.screen_market(s)
        self.assertEqual(codes(s), {"thin_liquidity", "no_sells"})


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.s = screen.parse_new_pools(pools_body("TOKEN1", SOL), NOW)[0]

    def test_info_red_flags(self):
        screen.screen_info(self.s, {"is_honeypot": "yes", "developer_holding_percentage": "98.36",
                                    "holders": {"distribution_percentage": {"top_10": "55"}}, "gt_score": 9.7})
        self.assertEqual(self.s.finish().verdict, "HIGH RISK")
        self.assertEqual(codes(self.s), {"honeypot", "dev_holding", "top10", "gt_score"})
        self.assertIn("98.4%", next(f.text for f in self.s.findings if f.code == "dev_holding"))

    def test_chain_overrules_api(self):
        screen.screen_chain(self.s, mint(mint_authority="AUTHxyz"), {"mint_authority": "no", "freeze_authority": "no"})
        self.assertIn("mint_authority", codes(self.s))
        self.assertIn("data_mismatch", codes(self.s))
        self.assertEqual(self.s.finish().verdict, "HIGH RISK")

    def test_token2022_latent_risks(self):
        ext = {
            "permanentDelegate": {"delegate": "DEL1"},
            "transferFeeConfig": {"transferFeeConfigAuthority": "A1",
                                  "newerTransferFee": {"transferFeeBasisPoints": 0},
                                  "olderTransferFee": {"transferFeeBasisPoints": 0}},
            "transferHook": {"authority": "A1", "programId": None},
        }
        screen.screen_chain(self.s, mint(program="spl-token-2022", extensions=ext), None)
        self.assertEqual(codes(self.s), {"permanent_delegate", "transfer_fee_authority",
                                         "transfer_hook_authority", "authorities_revoked"})

    def test_clean_token(self):
        screen.screen_chain(self.s, mint(), {"mint_authority": "no", "freeze_authority": "no"})
        self.assertEqual(self.s.finish().verdict, "NO RED FLAGS")


class GroundingTests(unittest.TestCase):
    def test_numbers_must_come_from_evidence(self):
        s = screen.parse_new_pools(pools_body("TOKEN1", SOL), NOW)[0]
        screen.screen_info(s, {"developer_holding_percentage": "98.36"})
        ev = brief.evidence([s.finish().to_dict()], skipped=4)
        self.assertTrue(brief.grounded("One pool, the creator holds 98.4% and 4 were skipped.", ev)[0])
        ok, bad = brief.grounded("The creator holds 71% of a $2,000,000 pool.", ev)
        self.assertFalse(ok)
        self.assertEqual(bad, ["71", "2e+06"])


class DiscordTests(unittest.TestCase):
    def test_messages_stay_inside_discord_limits(self):
        s = screen.parse_new_pools(pools_body("TOKEN1", SOL), NOW)[0]
        for i in range(8):
            s.add("caution", f"c{i}", "x" * 120, "src")
        many = [s.finish().to_dict()] * 23
        payloads = discord.scan_payloads(many, "summary", "template")
        self.assertEqual(sum(len(p["embeds"]) for p in payloads), 23)
        for p in payloads:
            self.assertLessEqual(len(p["embeds"]), 10)
            self.assertLessEqual(sum(discord._embed_size(e) for e in p["embeds"]), 6000)
        self.assertIsNotNone(payloads[0]["content"])
        self.assertIsNone(payloads[1]["content"])


class StoreTests(unittest.TestCase):
    def test_grading_and_track_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            for pool, verdict in (("A", "HIGH RISK"), ("B", "NO RED FLAGS"), ("C", "HIGH RISK")):
                store.record({"pool": pool, "symbol": pool, "token": "T", "verdict": verdict,
                              "price_usd": 1.0, "reserve_usd": 10_000.0})
            store.db.execute("UPDATE calls SET called_at = ?", (time.time() - 25 * 3600,))
            due = {r["pool"]: r for r in store.due_for_grading(24)}
            self.assertEqual(set(due), {"A", "B", "C"})
            self.assertTrue(store.grade(due["A"], 0.1, 9_000)["collapsed"])      # price -90%
            self.assertFalse(store.grade(due["B"], 1.2, 12_000)["collapsed"])
            self.assertTrue(store.grade(due["C"], None, None)["collapsed"])      # pool gone
            rec = store.track_record()
            self.assertEqual(rec["by_verdict"]["HIGH RISK"], {"graded": 2, "collapsed": 2})
            self.assertEqual(rec["pending"], 0)
            store.close()


if __name__ == "__main__":
    unittest.main()
