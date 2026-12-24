"""Offline tests for executor.py against a fake Alpaca (no network): python3 test_executor.py"""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

import executor as X


class FakeAlpaca:
    def __init__(self, positions=None, options_level=3, shorting=True, entry_order=None):
        self.acct = {"equity": "24000", "last_equity": "24000", "buying_power": "48000", "options_trading_level": options_level,
                     "shorting_enabled": shorting}
        self.pos = positions or []
        self.posted = []
        self.entry_order = entry_order

    def __call__(self, method, path, **kw):
        if path == "/v2/account":
            return self.acct
        if path == "/v2/positions":
            return self.pos
        if path.startswith("/v2/assets/"):
            return {"shortable": True, "easy_to_borrow": True}
        if path == "/v2/orders" and method == "POST":
            self.posted.append(kw["json"])
            return {"id": f"o{len(self.posted)}"}
        if method == "DELETE" and path.startswith("/v2/orders/"):
            self.deleted = getattr(self, "deleted", []) + [path.rsplit("/", 1)[1]]
            return {}
        if path == "/v2/orders:by_client_order_id":
            if not self.entry_order:
                raise RuntimeError("404")
            return self.entry_order
        raise AssertionError(f"unexpected {method} {path}")


def make(fake, instrument="options"):
    tmp = TemporaryDirectory()
    ex = X.Executor(Path(tmp.name), None, "t", "1", record=lambda r: recs.append(r))
    ex._tmp = tmp
    ex.enabled = True
    ex._req = fake
    ex.p["instrument"] = instrument
    ex.p["max_positions"] = 999
    ex.p["scalp_last_entry"] = "24:00"  # tests must not depend on the time of day they run

    class Loop:
        def call_soon_threadsafe(self, fn):
            pass
    ex.loop = Loop()
    return ex


recs = []
OPT = {"symbol": "NVDA261204C00160000", "ask": 2.50, "bid": 2.40, "mid": 2.45, "fill_est": 2.48, "label": "NVDA 12/04 $160C"}
EV = {"id": "e1", "price": 160.8, "option": OPT,
      "exits": {"option_stop": 1.79, "option_target": 3.47, "stop": 159.12, "target": 163.95}}
RAW = {"symbol": "NVDA", "module": "scalp", "direction": "call", "play_id": "20261201-scalp-NVDA-C"}


def test_helpers():
    assert X.is_option_symbol("NVDA261204C00160000") and X.option_root("NVDA261204C00160000") == "NVDA"
    assert X.is_option_symbol("F261204P00012500") and X.option_root("F261204P00012500") == "F"
    assert not X.is_option_symbol("NVDA") and not X.is_option_symbol("GOOGL")
    # 24000 x 0.5% = 120 risk; per contract (2.48-1.79)*100 = 69 -> 1; cap 10% = 2400 / 248 = 9
    assert X.size_option(24000, 48000, 2.48, 1.79, 0.005, 0.10) == 1
    assert X.size_option(24000, 48000, 0.50, 0.36, 0.005, 0.10) == 8      # 120/14
    assert X.size_option(24000, 48000, 30.0, 21.6, 0.005, 0.10) == 0      # one contract risks 840 > 120
    assert X.holds_underlying([{"symbol": "NVDA261204C00160000"}], "NVDA")
    assert not X.holds_underlying([{"symbol": "NVDAX"}], "NVDA")


def test_enters_option():
    f = FakeAlpaca()
    make(f)._enter(dict(RAW), dict(EV))
    assert len(f.posted) == 1
    b = f.posted[0]
    assert b["symbol"] == OPT["symbol"] and b["side"] == "buy" and b["type"] == "limit" and b["time_in_force"] == "day"
    assert b["limit_price"] == "2.50" and b["qty"] == "1" and "order_class" not in b
    assert recs[-1]["instrument"] == "option" and recs[-1]["option_stop"] == 1.79


def test_put_buys_put_not_short():
    f = FakeAlpaca(shorting=False)
    ev = dict(EV, option=dict(OPT, symbol="NVDA261204P00158000"))
    make(f)._enter(dict(RAW, direction="put"), ev)
    assert f.posted and f.posted[0]["symbol"] == "NVDA261204P00158000" and f.posted[0]["side"] == "buy"


def test_falls_back_to_shares_without_contract():
    f = FakeAlpaca()
    ev = {"id": "e2", "price": 112.4, "note": "No contract met the rule (delta / spread / premium).",
          "exits": {"stop": 111.23, "target": 114.59}}
    make(f)._enter(dict(RAW, symbol="COIN"), ev)
    b = f.posted[0]
    assert b["symbol"] == "COIN" and b["order_class"] == "bracket"
    assert recs[-1]["instrument"] == "shares" and "No contract" in recs[-1]["fallback"]


def test_falls_back_when_option_level_too_low():
    f = FakeAlpaca(options_level=1)
    make(f)._enter(dict(RAW), dict(EV))
    assert f.posted[0]["symbol"] == "NVDA" and f.posted[0]["order_class"] == "bracket"


def test_shares_mode_unchanged():
    f = FakeAlpaca()
    make(f, instrument="shares")._enter(dict(RAW), dict(EV))
    assert f.posted[0]["symbol"] == "NVDA" and f.posted[0]["order_class"] == "bracket"


def test_skips_when_holding_option_on_underlying():
    f = FakeAlpaca(positions=[{"symbol": "NVDA261204C00160000"}])
    make(f)._enter(dict(RAW), dict(EV))
    assert not f.posted and recs[-1]["status"] == "skipped" and "already holding NVDA" in recs[-1]["reason"]


def test_exit_closes_option_position():
    f = FakeAlpaca(positions=[{"symbol": "NVDA261204C00160000", "qty": "3", "avg_entry_price": "2.50"}],
                   entry_order={"symbol": "NVDA261204C00160000", "status": "filled", "filled_avg_price": "2.50"})
    ex = make(f)
    ex._exit_option("20261201-scalp-NVDA-C", "NVDA", {"kind": "option_stop", "id": "x1"})
    b = f.posted[0]
    assert b == {"symbol": "NVDA261204C00160000", "qty": "3", "side": "sell", "type": "market",
                 "time_in_force": "day", "client_order_id": "rdx-20261201-scalp-NVDA-C"}
    assert "20261201-scalp-NVDA-C" in ex.closing


def test_exit_ignores_share_plays_and_missing_orders():
    f = FakeAlpaca(entry_order={"symbol": "LYV", "status": "filled", "filled_avg_price": "186.81"})
    assert make(f)._exit_option("20261130-swing-LYV-C", "LYV", {"kind": "stop"}) is False
    assert not f.posted
    f = FakeAlpaca()  # no desk order
    make(f)._exit_option("x", "LYV", {"kind": "stop"})
    assert not f.posted


LEGS = [{"id": "leg-stop", "type": "stop", "status": "held"}, {"id": "leg-tgt", "type": "limit", "status": "new"}]


def test_share_exit_without_bracket_legs_closes():
    # AMZN 12/21: partial fill, bracket legs cancelled with the parent -> nothing protected the 4 shares
    f = FakeAlpaca(positions=[{"symbol": "AMZN", "qty": "4"}],
                   entry_order={"symbol": "AMZN", "status": "canceled", "filled_qty": "4", "legs": []})
    make(f)._exit_shares("20261218-swing-AMZN-C", "AMZN", {"kind": "stop", "id": "20261218-swing-AMZN-C:stop"})
    assert f.posted == [{"symbol": "AMZN", "qty": "4", "side": "sell", "type": "market", "time_in_force": "day",
                         "client_order_id": "rdx-20261218-swing-AMZN-C"}]


def test_share_exit_leaves_auto_exits_to_live_bracket():
    f = FakeAlpaca(positions=[{"symbol": "LYV", "qty": "22"}],
                   entry_order={"symbol": "LYV", "status": "filled", "filled_qty": "22", "legs": LEGS})
    make(f)._exit_shares("p", "LYV", {"kind": "stop", "id": "p:auto:stop"})
    assert not f.posted


def test_share_exit_on_desk_level_cancels_legs_then_closes():
    f = FakeAlpaca(positions=[{"symbol": "LYV", "qty": "22"}],
                   entry_order={"symbol": "LYV", "status": "filled", "filled_qty": "22", "legs": LEGS})
    make(f)._exit_shares("p", "LYV", {"kind": "stop", "id": "p:stop"})
    assert f.deleted == ["leg-stop", "leg-tgt"] and f.posted[0]["side"] == "sell" and f.posted[0]["qty"] == "22"


def test_share_exit_covers_short():
    f = FakeAlpaca(positions=[{"symbol": "KRE", "qty": "-72"}],
                   entry_order={"symbol": "KRE", "status": "filled", "filled_qty": "72", "legs": []})
    make(f)._exit_shares("p", "KRE", {"kind": "target", "id": "p:target"})
    assert f.posted[0]["side"] == "buy" and f.posted[0]["qty"] == "72"


def test_on_exit_dedupes():
    f = FakeAlpaca(positions=[{"symbol": "NVDA261204C00160000", "qty": "1"}],
                   entry_order={"symbol": "NVDA261204C00160000", "status": "filled", "filled_avg_price": "2.50"})
    ex = make(f)
    asyncio.run(ex.on_exit({"play_id": "p1", "symbol": "NVDA"}, {"kind": "stop"}))
    asyncio.run(ex.on_exit({"play_id": "p1", "symbol": "NVDA"}, {"kind": "option_stop"}))
    assert len(f.posted) == 1


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
    print(f"{n} executor tests passed")
