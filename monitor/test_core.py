"""Offline tests: python3 -m pytest -q  (or python3 test_core.py)."""
from datetime import date, datetime, timedelta

import desk_core as c
from desk_core import ET, Item

D = date(2026, 11, 9)


def bar(hh, mm, o, h, l, cl, v=1000, vw=None):
    t = (datetime(2026, 11, 9, hh, 0, tzinfo=ET) + timedelta(minutes=mm)).astimezone(c.ZoneInfo("UTC"))
    return {"t": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "o": o, "h": h, "l": l, "c": cl, "v": v, "vw": vw or (h + l) / 2}


def test_time_parsing_nanoseconds():
    t = c.to_et("2026-11-09T15:00:01.123456789Z")
    assert (t.hour, t.minute, t.second) == (10, 0, 1)


def test_trade_filters():
    assert c.trade_crosses("above", 100, 100.01, 200, ["@"])
    assert not c.trade_crosses("above", 100, 100.01, 50, ["@"])      # odd lot
    assert not c.trade_crosses("above", 100, 100.5, 500, ["@", "Z"])  # out of sequence
    assert c.trade_crosses("below", 100, 99.9, 100, None)
    assert not c.trade_crosses("below", 100, 100.1, 100, None)


def test_first_bar_cross_respects_rth_and_arming():
    bars = [bar(9, 25, 99, 101, 98, 100), bar(9, 31, 99, 99.5, 98, 99), bar(10, 2, 99, 100.2, 99, 100)]
    hit = c.first_bar_cross("above", 100, bars, after=None)
    assert c.to_et(hit["t"]).minute == 2  # the 9:25 pre-market bar is ignored
    assert c.first_bar_cross("above", 100, bars, after=datetime(2026, 11, 9, 10, 5, tzinfo=ET)) is None


def test_opening_range():
    bars = [bar(9, 30 + i, 100, 100 + i * 0.1, 99 - i * 0.05, 100) for i in range(30)]
    assert c.opening_range(bars[:29], D, 30) is None  # 9:59 bar not complete yet
    bars.append(bar(10, 0, 100, 105, 90, 100))        # after the window: must not count
    hi, lo = c.opening_range(bars, D, 30)
    assert abs(hi - 102.9) < 1e-9 and abs(lo - (99 - 29 * 0.05)) < 1e-9


def test_session_stats_and_confirmation():
    bars = [bar(9, 30 + i, 100, 100.5, 99.5, 100, v=10000, vw=100) for i in range(60)]
    stats = c.session_stats(bars, D)
    assert abs(stats.vwap - 100) < 1e-9 and stats.volume == 600000
    item = Item({"symbol": "XLE", "kind": "entry", "trigger": {"type": "above", "price": 100.2},
                 "confirmation": {"rvol_min": 1.5, "vwap": "above", "max_extension_pct": 0.01, "spy_block_pct": 0.0075}})
    at = datetime(2026, 11, 9, 10, 30, tzinfo=ET)
    # 600k shares in 1/6.5 of the day vs 2M avg -> 1.95x
    checks = c.confirm_entry(item, "above", 100.2, 100.4, at, stats, 2_000_000, spy_change=-0.002)
    assert all(x.ok for x in checks), checks
    checks = c.confirm_entry(item, "above", 100.2, 102.0, at, stats, 2_000_000, spy_change=-0.01)
    names = {x.name for x in checks if not x.ok}
    assert names == {"extension", "market"}
    early = datetime(2026, 11, 9, 9, 40, tzinfo=ET)
    assert any(x.name == "open" and not x.ok for x in c.confirm_entry(item, "above", 100.2, 100.3, early, stats, 2e6, 0))
    # manual 22 A: max distance from VWAP (VWAP 100 here)
    item.raw["confirmation"]["max_vwap_dist_pct"] = 0.005
    near = {x.name: x.ok for x in c.confirm_entry(item, "above", 100.2, 100.4, at, stats, 2e6, 0.001)}
    assert near["vwap_dist"] is True
    far = {x.name: x.ok for x in c.confirm_entry(item, "above", 100.6, 100.6, at, stats, 2e6, 0.001)}
    assert far["vwap_dist"] is False and far["vwap"] is True
    put = Item({"symbol": "XLE", "kind": "entry", "trigger": {"type": "below", "price": 99.4},
                "confirmation": {"vwap": "below", "max_vwap_dist_pct": 0.005}})
    assert {x.name: x.ok for x in c.confirm_entry(put, "below", 99.4, 99.4, at, stats, None, None)}["vwap_dist"] is False
    # wrong side of VWAP is reported by the vwap check only
    assert "vwap_dist" not in {x.name for x in c.confirm_entry(put, "below", 100.4, 100.4, at, stats, None, None)}


def test_occ_and_contract_pick():
    assert c.occ_label("XLE261219C00096000") == "XLE 12/19 $96C"
    p = c.parse_occ("SPY261110P00575500")
    assert p["strike"] == 575.5 and p["type"] == "put"
    chain = {
        "SPY261110C00580000": {"latestQuote": {"bp": 1.00, "ap": 1.04}, "greeks": {"delta": 0.52}},
        "SPY261110C00585000": {"latestQuote": {"bp": 0.40, "ap": 0.60}, "greeks": {"delta": 0.30}},  # delta too low
        "SPY261110C00578000": {"latestQuote": {"bp": 1.80, "ap": 2.20}, "greeks": {"delta": 0.60}},  # spread 20%
        "SPY261120C00580000": {"latestQuote": {"bp": 3.0, "ap": 3.05}, "greeks": {"delta": 0.51}},   # dte 11
    }
    rule = {"dte": [0, 7], "delta": [0.4, 0.6], "max_spread_pct": 0.05, "max_premium": 200}
    sym, q = c.pick_contract(chain, "call", rule, D)
    assert sym == "SPY261110C00580000" and q["mid"] == 1.02
    assert c.est_fill(q, 0.25, "buy") == 1.03 and c.est_fill(q, 0.25, "sell") == 1.01


def test_orb_resolution_and_event_message():
    item = Item({"id": "s1", "play_id": "20261109-scalp-SPY-C", "symbol": "SPY", "kind": "entry", "module": "scalp",
                 "setup": "orb", "direction": "call", "trigger": {"type": "orb_high", "minutes": 30},
                 "plan": "stop -28% / target +40%"})
    assert c.resolve_level(item, None) is None
    assert c.resolve_level(item, (581.2, 578.0)) == ("above", 581.2)
    at = datetime(2026, 11, 9, 10, 12, 3, tzinfo=ET)
    q = {"bid": 1.0, "ask": 1.04, "mid": 1.02, "spread_pct": 0.039, "delta": 0.52, "iv": 0.18, "quote_time": None}
    ev = c.build_event(item, kind="entry", at=at, level=581.2, price=581.3, source="stream",
                       checks=[c.Check("vwap", True, "above VWAP 580.10")], option_symbol="SPY261110C00580000", quote=q)
    assert ev["confirmed"] and ev["option"]["fill_est"] == 1.03 and ev["play_id"] == "20261109-scalp-SPY-C"
    msg = c.format_alert(item, ev)
    assert "TRIGGER · SPY ↑ 581.20" in msg and "SPY 11/10 $580C" in msg and "Paper buy est. 1.03" in msg


def test_same_time_rvol():
    bars = []
    for day in range(2, 9):  # Nov 2-8 (weekend days are skipped by in_rth)
        for i in range(390):
            tt = (datetime(2026, 11, day, 9, 30, tzinfo=ET) + timedelta(minutes=i)).astimezone(c.ZoneInfo("UTC"))
            bars.append({"t": tt.strftime("%Y-%m-%dT%H:%M:%SZ"), "h": 1, "l": 1, "c": 1, "v": 100})
    prof = c.same_time_profile(bars, D, 10)
    assert len(prof) == 5  # Mon-Fri only
    at = datetime(2026, 11, 9, 10, 0, tzinfo=ET)  # minute 30 -> 31 bars = 3100 shares on average
    assert abs(c.rvol_same_time(6200, at, prof) - 2.0) < 1e-9


def test_rs_exemption():
    stats = c.SessionStats(vwap=50.0, volume=1, high=None, low=None)
    at = datetime(2026, 11, 9, 11, 0, tzinfo=ET)
    base = {"symbol": "AMAT", "kind": "entry", "direction": "put", "trigger": {"type": "below", "price": 50},
            "confirmation": {"spy_block_pct": 0.0075}}
    plain = Item(base)
    ex = Item(dict(base, confirmation={"spy_block_pct": 0.0075, "rs_exempt": {"min_move_pct": 0.01, "hard_block_pct": 0.015}}))
    mk = lambda it, spy, und: [x for x in c.confirm_entry(it, "below", 50, 49.9, at, stats, None, spy, underlying_change=und) if x.name == "market"][0]
    assert not mk(plain, 0.009, -0.02).ok           # SPY +0.9% blocks puts
    assert mk(ex, 0.009, -0.02).ok                  # exempt: stock -2% with the trade
    assert not mk(ex, 0.009, -0.005).ok             # stock not moving enough
    assert not mk(ex, 0.016, -0.03).ok              # past the hard block


def test_active_items_filters():
    feed = {"watch": [
        {"symbol": "A", "trigger": {"type": "above", "price": 1}, "expires": "2026-11-08"},
        {"symbol": "B", "trigger": {"type": "above", "price": 1}, "status": "done"},
        {"symbol": "C", "trigger": {"type": "above", "price": 1}, "expires": "2026-11-09"},
        {"symbol": "D"},
    ]}
    assert [i.symbol for i in c.active_items(feed, D)] == ["C"]




def test_reclaim_zone_and_level():
    # AMD 11/11 shape: open 543, flush into the 525 shelf by 9:45-9:50, reclaim VWAP after
    path = [543, 532, 528, 524, 523.2, 526, 530, 534, 539, 543]
    bars = [bar(9, 30 + 5 * i, p + 1, p + 1.5, p - 1.2, p, v=500000) for i, p in enumerate(path)]
    zone = [522.4, 527.6]
    t = c.zone_touch(bars, zone, ["09:45", "11:30"], D)
    assert (t.hour, t.minute) == (9, 45)  # the 9:35/9:40 bars are outside the window
    assert c.zone_touch(bars, zone, ["10:30", "11:30"], D) is None
    vwap = c.session_stats(bars, D).vwap
    assert c.reclaim_level("above", zone, vwap) == max(vwap, 527.6)
    assert c.reclaim_level("below", [560, 565], 533.0) == 533.0
    assert c.in_window(datetime(2026, 11, 9, 11, 29, tzinfo=ET), ["09:45", "11:30"])
    assert not c.in_window(datetime(2026, 11, 9, 11, 30, tzinfo=ET), ["09:45", "11:30"])


def test_executor_sizing_and_bracket():
    import executor as x
    # $2,000 equity, 0.5% risk = $10; 1% stop on a $100 stock = $1/share -> 10 shares; 50% cap = 10 shares
    assert x.size_order(2000, 4000, 100.0, 99.0, 0.005, 0.5) == 10
    # tight stop: risk allows 100 shares but the 50% position cap allows 10
    assert x.size_order(2000, 4000, 100.0, 99.9, 0.005, 0.5) == 10
    assert x.size_order(2000, 4000, 900.0, 891.0, 0.005, 0.5) == 1
    assert x.size_order(2000, 100, 100.0, 99.0, 0.005, 0.5) == 0      # no buying power
    assert x.size_order(2000, 4000, 100.0, 100.0, 0.005, 0.5) == 0    # no stop distance
    b = x.bracket_body("AMD", "buy", 3, 250.0, 247.5, 255.0, "day", 0.002, "rd-x")
    assert b["limit_price"] == "250.5" and b["order_class"] == "bracket"
    assert b["stop_loss"]["stop_price"] == "247.5" and b["take_profit"]["limit_price"] == "255.0"
    s = x.bracket_body("AMD", "sell", 3, 250.0, 252.5, 245.0, "day", 0.002, "rd-x")
    assert s["limit_price"] == "249.5"


def test_executor_off_without_paper_keys(tmp_path=None):
    import tempfile
    from pathlib import Path
    import executor as x
    d = Path(tempfile.mkdtemp())
    assert not x.Executor(d, None, "t", "1", lambda e: None).enabled
    (d / "exec.env").write_text("EXEC_MODE=live\nEXEC_KEY_ID=a\nEXEC_SECRET_KEY=b\n")
    assert not x.Executor(d, None, "t", "1", lambda e: None).enabled   # live is refused
    (d / "exec.env").write_text("EXEC_MODE=paper\nEXEC_KEY_ID=a\nEXEC_SECRET_KEY=b\n")
    assert x.Executor(d, None, "t", "1", lambda e: None).enabled


# ---------------------------------------------------------------- live intraday discovery (manual 14)
def _profile(per_min=1000.0, days=10):
    return {date(2026, 10, 20 + k): [per_min * (m + 1) for m in range(390)] for k in range(days)}


def _break_day(high_at=30, base_lo=104.2, end_min=90, vol=2000):
    """Rises to 105 at minute `high_at`, then holds in a base above `base_lo` until minute `end_min`."""
    out = []
    for m in range(end_min):
        if m < high_at:
            px = 100 + 4.5 * m / high_at
            out.append(bar(9, 30 + m, px, px + 0.2, px - 0.2, px + 0.1, v=vol, vw=px))
        elif m == high_at:
            out.append(bar(9, 30 + m, 104.6, 105.0, 104.5, 104.8, v=vol, vw=104.8))
        else:
            out.append(bar(9, 30 + m, 104.6, 104.9, base_lo, 104.7, v=vol, vw=104.6))
    return out


def test_scan_movers_group_and_lane():
    syms = {"NVDA": {"group": "SMH"}, "AMD": {"group": "SMH"}, "SMH": {}, "XBI": {}, "MRVL": {"lane": True},
            "SPY": {"index": True}, "HOOD": {"group": "XLF"}}
    moves = {"NVDA": 0.03, "AMD": -0.02, "SMH": 0.012, "XBI": 0.005, "MRVL": -0.04, "SPY": 0.006, "HOOD": 0.05}
    # defaults: own direction, with SPY's day. SPY is up, so the puts (AMD, MRVL) go; XBI moved < 1%; HOOD excluded
    got = c.scan_movers(syms, moves, {"HOOD"}, c.scan_params({"params": {"top_n": 3}}))
    assert [(s, d) for s, d, _ in got] == [("NVDA", "call"), ("SMH", "call"), ("SPY", "call")]
    # without the SPY rule and with the group rule: AMD is down while SMH is up (skipped); MRVL (lane) counts
    p = c.scan_params({"params": {"top_n": 3, "with_spy": False, "with_group": True}})
    got = c.scan_movers(syms, moves, {"HOOD"}, p)
    assert [(s, d) for s, d, _ in got] == [("MRVL", "put"), ("NVDA", "call"), ("SMH", "call")]
    assert c.sector_today("call", 0.012) == "agree" and c.sector_today("put", 0.012) == "disagree"
    assert c.sector_today("put", 0.001) == "flat" and c.sector_today("call", None) is None
    assert c.snapshot_moves({"X": {"latestTrade": {"p": 110}, "prevDailyBar": {"c": 100}}})["X"] - 0.1 < 1e-9


def test_scan_symbols_accepts_published_list():
    want = {"NVDA": "SMH", "SPY": None}
    for syms in ({"nvda": {"group": "SMH"}, "SPY": None},
                 [{"symbol": "NVDA", "group": "SMH"}, {"symbol": "SPY", "index": True}, {"group": "X"}, None]):
        assert {k: v.get("group") for k, v in c.scan_symbols({"symbols": syms}).items()} == want
    assert c.scan_symbols({"symbols": ["amd"]}) == {"AMD": {}}
    assert c.scan_symbols({"symbols": "junk"}) == {} and c.scan_symbols({}) == {}


def test_intraday_break_qualifies():
    p = c.scan_params({})
    now = datetime(2026, 11, 9, 11, 0, tzinfo=ET)
    setup, why = c.intraday_break(_break_day(), D, now, "call", p, _profile())
    assert setup and not why, why
    assert setup["trigger"] == 105.0 and setup["stop"] == 104.2
    assert setup["held_min"] == 59 and abs(setup["rvol"] - 2.0) < 1e-9


def test_intraday_break_rejections():
    p = c.scan_params({})
    now = datetime(2026, 11, 9, 11, 0, tzinfo=ET)
    # high set too recently
    _, why = c.intraday_break(_break_day(high_at=75), D, now, "call", p, _profile())
    assert "set" in why
    # base too deep
    _, why = c.intraday_break(_break_day(base_lo=102.5), D, now, "call", p, _profile())
    assert "deep" in why
    # volume too light
    _, why = c.intraday_break(_break_day(vol=800), D, now, "call", p, _profile())
    assert "volume" in why
    # wrong side of VWAP for a put
    _, why = c.intraday_break(_break_day(), D, now, "put", p, _profile())
    assert why
    # a bar still forming at `now` is ignored, and no history means no volume read
    _, why = c.intraday_break(_break_day(), D, now, "call", p, None)
    assert why == "no volume history"


def test_discovery_item_is_tracking_only_by_default():
    p = c.scan_params({})
    now = datetime(2026, 11, 9, 11, 0, tzinfo=ET)
    setup, _ = c.intraday_break(_break_day(), D, now, "call", p, _profile())
    raw = c.discovery_item("NVDA", "call", setup, p, now, {"group": "SMH"})
    it = Item(raw)
    assert it.id == "20261109-scalp-NVDA-C-intra:entry" and raw["track_only"] and raw["quiet"]
    assert c.resolve_level(it, None) == ("above", 105.0)
    assert raw["stock_stop"] == 104.2 and abs(raw["target_stock"] - 106.6) < 1e-9
    assert it.armed_after == now
    assert c.active_items({"watch": [raw]}, D)
    p2 = c.scan_params({"params": {"execute": True, "telegram": True}})
    raw2 = c.discovery_item("NVDA", "put", dict(setup, trigger=95.0, stop=96.0), p2, now, {})
    assert not raw2["track_only"] and not raw2["quiet"] and raw2["trigger"]["type"] == "below"
    assert raw2["target_stock"] == 93.0
    raw3 = c.discovery_item("NVDA", "call", setup, c.scan_params({"params": {"execute": True}}), now, {})
    assert not raw3["track_only"] and not raw3["quiet"]   # execution on must not be silenced into never ordering


def test_monitor_scan_once_arms_and_survives_restart():
    import asyncio
    import monitor as mon

    class FakeRest:
        def stock_snapshots_many(self, syms):
            px = {"NVDA": (104.7, 100.0), "SMH": (101.5, 100.0), "AMD": (97.0, 100.0), "INTC": (103.0, 100.0),
                  "SPY": (100.4, 100.0)}
            return {s: {"latestTrade": {"p": a}, "prevDailyBar": {"c": b}} for s, (a, b) in px.items() if s in syms}

        def minute_bars(self, syms, start):
            return {s: _break_day() if s == "NVDA" else _break_day(high_at=75) for s in syms}

        def rvol_profile(self, sym, today):
            return _profile()

    class FakeRepo:
        def __init__(self):
            self.pending = []

        def todays_events(self, d):
            return list(self.pending)

    m = mon.Monitor.__new__(mon.Monitor)
    m.rest, m.repo, m.today, m.market_open = FakeRest(), FakeRepo(), D, True
    m.items, m.discovered, m.auto_items, m.auto_plays, m.fired = [], [], [], set(), set()
    m.scan_note, m.ws, m.stream_ok, m.subscribed = "", None, False, set()
    m.feed_meta = {"scan": {"symbols": [{"symbol": "NVDA", "group": "SMH"}, {"symbol": "AMD", "group": "SMH"},
                                        {"symbol": "INTC", "group": "SMH"}, {"symbol": "SMH", "etf": True}],
                            "exclude": ["INTC"]}}
    p = c.scan_params(m.feed_meta["scan"])
    early = datetime(2026, 11, 9, 9, 50, tzinfo=ET)
    asyncio.run(m.scan_once(early, p))
    assert not m.discovered                                  # before 10:00 nothing runs
    now = datetime(2026, 11, 9, 11, 0, tzinfo=ET)
    asyncio.run(m.scan_once(now, p))
    assert [i.symbol for i in m.discovered] == ["NVDA"], m.scan_note   # SMH's high is too fresh; AMD against SPY; INTC excluded
    ev = m.repo.pending[0]
    assert ev["kind"] == "discovery" and "item_id" not in ev and ev["group_move_pct"] == 1.5
    assert ev["sector_today"] == "agree" and ev["spy_move_pct"] == 0.4
    assert any(i.id == "20261109-scalp-NVDA-C-intra:entry" for i in m.stock_items())
    asyncio.run(m.scan_once(now + timedelta(minutes=1), p))
    assert len(m.discovered) == 1                            # never the same name twice
    # restart: the found item comes back from the events file and is not treated as already fired
    m2 = mon.Monitor.__new__(mon.Monitor)
    m2.repo, m2.items, m2.auto_items = m.repo, [], []
    for a in ("fired", "auto_plays", "track_only", "touched"):
        setattr(m2, a, set() if a != "touched" else {})
    m2.unconfirmed, m2.bars, m2.orb, m2.vwap, m2.discovered = {}, {}, {}, {}, []
    m2.new_day(D)
    assert [i.symbol for i in m2.discovered] == ["NVDA"] and not m2.fired



def test_time_exit_and_late_scalps():
    # normal day 15:05; 13:00 half-day (12/24) -> 12:05
    t = datetime(2026, 12, 24, 11, 0, tzinfo=ET)
    assert c.time_exit_at(t).strftime("%H:%M") == "15:05"
    assert c.time_exit_at(t, datetime(2026, 12, 24, 13, 0, tzinfo=ET)).strftime("%H:%M") == "12:05"
    assert c.time_exit_at(t, datetime(2026, 12, 26, 16, 0, tzinfo=ET)).strftime("%H:%M") == "15:05"  # stale close
    bars = [bar(9, 30 + i, 100, 100.5, 99.5, 100, v=10000, vw=100) for i in range(60)]
    stats = c.session_stats(bars, D)
    scalp = Item({"symbol": "ANT", "kind": "entry", "module": "scalp", "trigger": {"type": "above", "price": 100.2},
                  "confirmation": {"vwap": "above"}})
    late = {x.name: x.ok for x in c.confirm_entry(scalp, "above", 100.2, 100.3, datetime(2026, 12, 23, 15, 12, tzinfo=ET), stats, 2e6, 0.001)}
    assert late.get("late") is False  # ANT 12/23 15:12 must not confirm
    ok = {x.name: x.ok for x in c.confirm_entry(scalp, "above", 100.2, 100.3, datetime(2026, 12, 23, 14, 59, tzinfo=ET), stats, 2e6, 0.001)}
    assert "late" not in ok
    half = {x.name: x.ok for x in c.confirm_entry(scalp, "above", 100.2, 100.3, datetime(2026, 12, 24, 12, 1, tzinfo=ET), stats, 2e6, 0.001,
                                                   session_close=datetime(2026, 12, 24, 13, 0, tzinfo=ET))}
    assert half.get("late") is False
    swing = Item(dict(scalp.raw, module="swing"))
    assert "late" not in {x.name for x in c.confirm_entry(swing, "above", 100.2, 100.3, datetime(2026, 12, 23, 15, 30, tzinfo=ET), stats, 2e6, 0.001)}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_pdt_block():
    import executor as x
    assert x.pdt_block("scalp", {"equity": "1972.76", "daytrade_count": 4}) .startswith("PDT:")
    assert x.pdt_block("scalp", {"equity": "1972.76", "daytrade_count": 0, "pattern_day_trader": True}).startswith("PDT:")
    assert x.pdt_block("scalp", {"equity": "1972.76", "daytrade_count": 2}) is None
    assert x.pdt_block("swing", {"equity": "1972.76", "daytrade_count": 4}) is None
    assert x.pdt_block("scalp", {"equity": "30000", "daytrade_count": 5}) is None
