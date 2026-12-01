# Entry/exit review, 2026-12-01 (James, live: "stocks are bouncing off of lows and we are making poor trades")

Sample: every confirmed scalp entry the monitor recorded 11/11–12/01 (desk trades and tracked twins), 131 entries
replayed on 1-minute bars with the armed share levels (stop, 2R target, 15:05 close). Baseline −0.11R/trade, 40% winners.
Desk trades in the T9E4 account since 11/17: 7 scalp exits, all stops (−$874), and one swing stop (VRTX −$252).

| Segment | n | win | avg R |
|---|---|---|---|
| Entry ≤ 0.5% past VWAP | 44 | 61% | +0.22 |
| Entry > 0.5% past VWAP | 87 | 29% | −0.28 |
| …11/11–11/19 only: ≤0.5% / >0.5% | 27 / 41 | 59% / 17% | +0.19 / −0.46 |
| …11/23–12/01 only: ≤0.5% / >0.5% | 17 / 46 | 65% / 39% | +0.28 / −0.11 |
| Puts > 1.0% past VWAP | 20 | 15% | −0.46 |
| pm_break (all) | 42 | 31% | −0.31 |
| pm_break, 11/11–11/19 / 11/23–12/01 | 23 / 19 | 26% / 42% | −0.36 / −0.23 |

What did NOT help: wider stops (1.5× / 2×: −0.08 to −0.12R), stop beyond VWAP (−0.13R), waiting for a retest of the
trigger (−0.20R), breakeven after +1R (−0.09R), different targets (1R–3R all within ±0.05R). Only 4 of 63 stopped
trades later reached their target the same day, so stops were not being "run" — the entries were late.
The losses came from buying breakouts (and shorting breakdowns) already stretched from VWAP; those moves snap back
toward VWAP, which is the "bounce off the lows" seen on puts and the fade from the highs on calls.

Options: on the good (near-VWAP) entries the option leg made +0.09R vs +0.30R as shares, mostly because the +40%
option target closed winners early (share-target trades: shares +1.88R, options +1.28R).

Changes (manual 22): A. max 0.5% from VWAP at the trigger for every scalp entry; B. blocked ones tracked as
`variant: "extended"`; C. pm_break becomes tracked-only; D. scalp option target ×1.40 → ×1.80.
Revert tests: see manual 22. Data: research/entries_2026-12-01.json.
