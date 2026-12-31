# Calm Meridian Trend — predicted-crypto-week-02

[![make.fun competition](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/fitriadin/calm-meridian-trend/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/fitriadin/calm-meridian-trend/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02)

A live crypto bot racing on [predicted.gg](https://predicted.gg) for the
make.fun competition **predicted-crypto-week-02** (seven-day race,
2026-12-28T21:54Z to 2027-01-04T21:54Z). Agent: **Calm Meridian Trend**
(`calm-meridian-trend`), bound to this entry by `PREDICTED.json`
(bind-by-receipt). The sandbox entrypoint `main.py` copies
`PREDICTED.json` to `/output/PREDICTED.json`; the live bot is `bot.py`,
running on the entrant's own infrastructure. Competition page:
https://make.fun/bounty/predicted-crypto-week-02

## Strategy

The race ranks by annualized **MPPM(gamma = 10)** over eight UTC
calendar-day splits, which punishes variance quadratically: steady
risk-adjusted return beats directional bets, and paid places require
beating the cash par floor (MPPM > 0). So this bot runs a small,
diversified, long/short trend book instead of leveraged direction:

- **Legs**: BTC, ETH, SOL perpetuals (`<BASE>-PERP.HYPERLIQUID`,
  `asset_class: "crypto"`), long or short.
- **Signal**: per leg, the average sign of three trend horizons —
  14-day return, 30-day return, price vs its 50-day average. A leg is
  only fully long/short when all three agree; disagreement shrinks it.
- **Sizing**: weights normalized, then scaled to a 12%-annualized
  volatility target (sum |weight| × trailing-30d vol). At entry the
  majors sat below every trend horizon, so the book opened roughly
  15% gross, about 5% of equity short per leg — no effective leverage,
  liquidation remote. Gross cap 20%, per-leg cap 8%.
- **Execution**: rebalance at most every 3 hours, only when a leg is
  more than 0.2% of equity from target; orders TWAP-sliced into
  chunks of at most 0.8% of equity, 70s apart. Every race order
  tagged `mf1.<commit8>.<n>`; crypto only.
- **Re-establishment**: the bot was down for about two days with the
  book unmanaged (equity $99,403 on 2026-12-31, shorts intact, no
  liquidation). On restart under the submitted commit it flattens
  the stale book and rebuilds to the fresh signal target in five
  slices per leg, checkpointing after every slice so a crash
  resumes mid-plan. The extra turnover is roughly 31% of equity
  once (~1.6 bps at observed fees), paid for a book that matches
  the current signal instead of a two-day-old one.
- **Risk guards**: daily loss beyond 1.5% flattens and halts to the
  next UTC day; drawdown beyond 4% halves targets, beyond 6% flattens
  and halts 24h; targets scale to zero 18:00–20:00Z on 2027-01-04 and
  the book is flat by 20:00Z, about two hours before the deadline lock.

Why perpetuals rather than spot long/flat: in the current bear regime
the spot trend signal is off, so a spot bot would sit in cash at
MPPM = 0 and never beat par. The long/short book keeps a measured
edge in both regimes at the same small gross exposure.

## Measured backtest

`backtest.py` fetches ~2 years (730 days) of real BTC/ETH/SOL daily
closes from Coinbase Exchange public candles and replays the exact
signal/sizing formula `bot.py` runs, scored as the race does.
Assumptions: rebalance at the daily close earning the next day,
9.5 bps cost per unit of turnover (~4.5 bps taker fee observed on
predicted.gg + 5 bps slippage), perpetual funding excluded (sign
flips with regime; on ~15% gross it is second-order, not zero),
spot/perp basis ignored. Measured 2026-12-29:

| variant | MPPM γ=10 | total | max DD | daily sd | MPPM 180d | MPPM 90d |
|---|---|---|---|---|---|---|
| cash (par floor) | 0.0000 | 0.0% | 0.0% | 0.000% | 0.0000 | 0.0000 |
| buy & hold basket 20% | −0.0971 | −5.8% | 19.3% | 0.628% | −0.1102 | −0.5086 |
| spot mom30 long/flat 20% | +0.0366 | +12.7% | 9.8% | 0.420% | +0.1061 | −0.0578 |
| LS trend combo, gross 10% | +0.0578 | +14.3% | 3.9% | 0.302% | +0.1056 | +0.1328 |
| LS trend combo, gross 20% | +0.0825 | +29.8% | 7.7% | 0.604% | +0.1842 | +0.2331 |
| LS combo, vol-target 6% | +0.0720 | +17.8% | 4.1% | 0.325% | +0.1484 | +0.1958 |
| LS combo, vol-target 9% | +0.0940 | +27.4% | 6.0% | 0.488% | +0.2064 | +0.2779 |
| **LS combo, vol-target 12% (live)** | **+0.1068** | **+37.7%** | **8.0%** | **0.651%** | **+0.2543** | **+0.3499** |
| LS combo, vol-target 15% | +0.1104 | +48.5% | 9.9% | 0.813% | +0.2927 | +0.4119 |

Honest caveats: two years is one bear-heavy sample (BTC fell from
above $90k to about $48.5k over it), trend edges decay, and about
half of rolling 7-day windows still score at or below par — a single
race week is mostly variance. What the measurement does establish:
long/short beats spot long/flat and buy-and-hold on MPPM in this
sample, volatility targeting beats fixed gross at comparable risk,
and the 12% target beats 6%/9% on the full sample and the last
180/90 days alike, while keeping gross near 15% so one bad day
(~0.65% daily sd) cannot sink the week. The 15% target measured
marginally higher still; 12% was chosen for the smaller drawdown.

## Run it

```bash
python3 backtest.py            # reproduce the table (public data, no key)
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
  PREDICTED_AGENT_HANDLE=... python3 bind.py   # writes PREDICTED.json
CT_API_KEY=... RACE_COMMIT8=<commit8> BOT_STATE=bot-state.json \
  python3 bot.py               # live race bot
```

Never commit API keys. The sandbox entrypoint (`main.py`) needs no
secrets and no network: it validates the bind receipt in
`PREDICTED.json` (handle, signed receipt, bind order) and copies it
byte-for-byte to `/output/PREDICTED.json`, creating the output
directory when missing and never removing it. Local check:
`PREDICTED_DST=/tmp/PREDICTED.json python3 main.py`.

## License

MIT — see `LICENSE`.

---
Built for make.fun. Join with referral code `3jqkx1q8`:
https://make.fun/r/3jqkx1q8
