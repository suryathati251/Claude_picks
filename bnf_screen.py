"""BNF (Takashi Kotegawa) 25-day moving-average bounce screen for nextpicks.

BNF's documented rules:
  * Measure how far price sits from its 25-day simple moving average
    ("kairi" = (close - SMA25) / SMA25 * 100).
  * Buy liquid stocks only at extreme negative deviations
    (he used -20% as the floor and -35% as a high-confidence level on
    2001-02 Japanese stocks).
  * Sell as the price returns to the 25-day average (deviation back to 0%).
  * Read the market's tone first: deviation alone is not enough in a
    one-way crash.
  * Cut losers quickly.

US large caps rarely stretch 20-35% below their 25-day average, so the page
also offers a volatility-adjusted mode: each stock's deviation is compared
with its own past deviations (a z-score), so -2.5 means "unusually stretched
for this stock".

Use it in either of two ways:
  * Multipage app: keep pages/2_BNF_Bounce.py next to your main script.
  * Inside the app's own menu (as nextpicks does): call render(tickers)
    from a branch of the menu, passing the tickers to screen.
To add the signal to your own ranking, call bnf_table(tickers) and merge
its columns on "Ticker".
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

DEFAULT_TICKERS = (
    "AAPL MSFT NVDA AMZN GOOG META TSLA AMD MU AVGO PLTR UBER CRM NFLX ABNB "
    "PYPL BABA SOFI HIMS ASTS IREN MP ZETA TOST MELI SE GRAB NIO SPOT ASML "
    "LRCX SNDK WDC CLS GNRC APP NBIS DELL PEP KHC VZ T PFE UNH MA V COST MCD "
    "TGT NKE REGN ZVRA ONDS DCTH ADUR"
)
MARKET_TICKERS = ("SPY", "QQQ")
SMA_DAYS = 25


# ---------------------------------------------------------------- data ----
@st.cache_data(ttl=3600, show_spinner=False)
def load_prices(tickers: tuple[str, ...], period: str = "2y") -> dict[str, pd.DataFrame]:
    """Daily OHLCV per ticker from Yahoo Finance (free; no API key needed)."""
    import yfinance as yf

    raw = yf.download(
        list(tickers), period=period, interval="1d", auto_adjust=True,
        group_by="ticker", progress=False, threads=True,
    )
    out: dict[str, pd.DataFrame] = {}
    for t in tickers:
        if isinstance(raw.columns, pd.MultiIndex):
            if t not in raw.columns.get_level_values(0):
                continue
            df = raw[t]
        else:
            df = raw
        df = df.dropna(subset=["Close"])
        if len(df) >= SMA_DAYS + 35:
            out[t] = df[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    return out


# ------------------------------------------------------------ indicators --
def deviation(close: pd.Series, n: int = SMA_DAYS) -> tuple[pd.Series, pd.Series]:
    """BNF's kairi: % distance of close from its n-day simple moving average."""
    sma = close.rolling(n).mean()
    return (close / sma - 1.0) * 100.0, sma


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + gain / loss)


def zscore(dev: pd.Series, window: int = 252) -> pd.Series:
    """How unusual today's deviation is versus this stock's own past year."""
    std = dev.rolling(window, min_periods=60).std()
    return dev / std


def past_signals(close: pd.Series, sma: pd.Series, trigger: pd.Series,
                 hold_days: int, stop_pct: float) -> dict:
    """Replays BNF's exits on every past signal for one stock.

    Entry: the close on the first day the trigger turns on.
    Exit: the first close back at or above the 25-day average, a close at or
    below the stop, or the close after hold_days, whichever comes first.
    """
    starts = trigger & ~trigger.shift(1, fill_value=False)
    idx = np.flatnonzero(starts.to_numpy())
    c, s = close.to_numpy(), sma.to_numpy()
    rets, days, hits = [], [], 0
    for i in idx:
        if i >= len(c) - 1:
            continue  # today's fresh signal has no outcome yet
        entry, stop = c[i], c[i] * (1 - stop_pct / 100)
        end = min(i + hold_days, len(c) - 1)
        exit_j = end
        for j in range(i + 1, end + 1):
            if c[j] >= s[j]:
                exit_j, hits = j, hits + 1
                break
            if c[j] <= stop:
                exit_j = j
                break
        rets.append(c[exit_j] / entry - 1)
        days.append(exit_j - i)
    n = len(rets)
    return {
        "Past signals": n,
        "Hit avg %": hits / n * 100 if n else np.nan,
        "Avg return %": float(np.mean(rets)) * 100 if n else np.nan,
        "Avg days": float(np.mean(days)) if n else np.nan,
    }


# ---------------------------------------------------------------- screen --
def label(dev: float, z: float, mode: str, buy: float, strong: float) -> str:
    x = z if mode == "zscore" else dev
    if np.isnan(x):
        return "—"
    if x <= strong:
        return "Strong buy"
    if x <= buy:
        return "Buy"
    if x <= buy / 2:
        return "Watch"
    return "—"


def bnf_table(tickers: list[str] | tuple[str, ...], mode: str = "pct",
              buy: float = -20.0, strong: float = -35.0,
              hold_days: int = 10, stop_pct: float = 8.0,
              prices: dict[str, pd.DataFrame] | None = None) -> pd.DataFrame:
    """One row per ticker with today's deviation, signal and backtest stats.

    mode "pct" compares the raw % deviation with buy/strong (BNF's original
    rule); mode "zscore" compares the volatility-adjusted z-score instead.
    """
    tickers = tuple(dict.fromkeys(t.strip().upper() for t in tickers if t.strip()))
    prices = prices if prices is not None else load_prices(tickers)
    rows = []
    for t in tickers:
        df = prices.get(t)
        if df is None:
            continue
        close, vol = df["Close"], df["Volume"]
        dev, sma = deviation(close)
        z = zscore(dev)
        trigger = (z <= buy) if mode == "zscore" else (dev <= buy)
        stats = past_signals(close, sma, trigger.fillna(False), hold_days, stop_pct)
        d, zz = float(dev.iloc[-1]), float(z.iloc[-1])
        avg_vol = vol.rolling(20).mean().iloc[-1]
        rows.append({
            "Ticker": t,
            "Price": float(close.iloc[-1]),
            "25-day avg": float(sma.iloc[-1]),
            "Deviation %": d,
            "Z-score": zz,
            "RSI 14": float(rsi(close).iloc[-1]),
            "Volume vs 20d": float(vol.iloc[-1] / avg_vol) if avg_vol else np.nan,
            "Upside to avg %": (float(sma.iloc[-1]) / float(close.iloc[-1]) - 1) * 100,
            "Signal": label(d, zz, mode, buy, strong),
            **stats,
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    order = {"Strong buy": 0, "Buy": 1, "Watch": 2, "—": 3}
    key = "Z-score" if mode == "zscore" else "Deviation %"
    return (out.assign(_o=out["Signal"].map(order))
               .sort_values(["_o", key]).drop(columns="_o").reset_index(drop=True))


def market_tone(prices: dict[str, pd.DataFrame]) -> list[str]:
    """BNF's 'read the market tone first' check on SPY and QQQ."""
    lines = []
    for t in MARKET_TICKERS:
        df = prices.get(t)
        if df is None:
            continue
        close = df["Close"]
        sma200 = close.rolling(200).mean()
        dev, _ = deviation(close)
        above = close.iloc[-1] > sma200.iloc[-1]
        rising = sma200.iloc[-1] > sma200.iloc[-21]
        trend = ("uptrend" if above and rising else
                 "downtrend" if not above and not rising else "mixed")
        lines.append(f"**{t}** {close.iloc[-1]:,.2f} · {dev.iloc[-1]:+.1f}% vs 25-day avg · "
                     f"{'above' if above else 'below'} its 200-day avg ({trend})")
    return lines


# -------------------------------------------------------------------- UI --
def render(default_tickers: str | None = None) -> None:
    st.header("BNF bounce screen")
    st.caption("Takashi Kotegawa's 25-day moving-average method: buy extreme drops, "
               "sell on the return to the average, cut losers fast.")

    with st.sidebar:
        st.subheader("BNF settings")
        tickers = st.text_area("Tickers", default_tickers or DEFAULT_TICKERS, height=140, key="bnf_tickers")
        mode_label = st.radio(
            "Threshold type",
            ["Volatility-adjusted (z-score)", "Fixed % (BNF original)"],
            key="bnf_mode",
            help="US large caps rarely fall 20% below their 25-day average. "
                 "The z-score compares each stock with its own history.",
        )
        mode = "zscore" if mode_label.startswith("Volatility") else "pct"
        if mode == "zscore":
            buy = st.slider("Buy at z-score ≤", -4.0, -1.0, -2.0, 0.25, key="bnf_zbuy")
            strong = st.slider("Strong buy at z-score ≤", -5.0, -1.5, -3.0, 0.25, key="bnf_zstrong")
        else:
            buy = st.slider("Buy at deviation ≤ %", -40, -5, -20, key="bnf_buy")
            strong = st.slider("Strong buy at deviation ≤ %", -50, -10, -35, key="bnf_strong")
        hold = st.slider("Max holding days", 3, 30, 10, key="bnf_hold")
        stop = st.slider("Stop loss %", 3, 20, 8, key="bnf_stop")

    names = tuple(dict.fromkeys(t.strip().upper() for t in tickers.replace(",", " ").split() if t.strip()))
    if not names:
        st.info("Add at least one ticker in the sidebar.")
        return

    with st.spinner(f"Loading {len(names)} tickers…"):
        prices = load_prices(tuple(dict.fromkeys(names + MARKET_TICKERS)))

    tone = market_tone(prices)
    if tone:
        st.markdown("**Market tone** (check before trading the bounce)  \n" + "  \n".join(tone))

    table = bnf_table(names, mode, buy, strong, hold, stop, prices=prices)
    if table.empty:
        st.warning("No price data came back. Check the tickers or try again in a minute.")
        return
    missing = sorted(set(names) - set(table["Ticker"]))
    if missing:
        st.caption("No data for: " + ", ".join(missing))

    hits = table[table["Signal"].isin(["Strong buy", "Buy"])]
    c1, c2, c3 = st.columns(3)
    c1.metric("Strong buy", int((table["Signal"] == "Strong buy").sum()))
    c2.metric("Buy", int((table["Signal"] == "Buy").sum()))
    c3.metric("Watch", int((table["Signal"] == "Watch").sum()))

    st.dataframe(
        table, hide_index=True,
        column_config={
            "Price": st.column_config.NumberColumn(format="$%.2f"),
            "25-day avg": st.column_config.NumberColumn(format="$%.2f"),
            "Deviation %": st.column_config.NumberColumn(format="%.1f%%"),
            "Z-score": st.column_config.NumberColumn(format="%.2f"),
            "RSI 14": st.column_config.NumberColumn(format="%.0f"),
            "Volume vs 20d": st.column_config.NumberColumn(format="%.1fx"),
            "Upside to avg %": st.column_config.NumberColumn(format="%.1f%%"),
            "Hit avg %": st.column_config.NumberColumn(
                format="%.0f%%", help="Share of past signals that closed back at the 25-day average "
                                      "before the stop or the time limit"),
            "Avg return %": st.column_config.NumberColumn(format="%.1f%%"),
            "Avg days": st.column_config.NumberColumn(format="%.1f"),
        },
    )
    st.caption("Past-signal stats replay the last 2 years: buy the first close past the threshold, "
               "sell at the first close back at the 25-day average, at the stop, or after the "
               "holding limit. Prices from Yahoo Finance, refreshed hourly.")

    pick = st.selectbox("Chart", table["Ticker"],
                        index=0 if hits.empty else int(hits.index[0]), key="bnf_chart")
    close = prices[pick]["Close"].iloc[-180:]
    dev, sma = deviation(prices[pick]["Close"])
    st.line_chart(pd.DataFrame({"Close": close, "25-day avg": sma.iloc[-180:]}))
    st.bar_chart(dev.iloc[-180:].rename("Deviation %"))

    with st.expander("BNF's rules"):
        st.markdown(
            "1. **Measure the stretch:** deviation = (close − 25-day average) ÷ 25-day average.\n"
            "2. **Buy only extremes:** he treated −20% as the floor and −35% as high-confidence "
            "on volatile 2001–02 Japanese stocks.\n"
            "3. **Sell on the return to the average** (deviation back to 0%).\n"
            "4. **Read the market tone first:** in a one-way crash, deviation alone is not enough.\n"
            "5. **In bull markets** he bought sector laggards after the leaders moved instead.\n"
            "6. **Hold days, not months,** and cut losers fast."
        )
