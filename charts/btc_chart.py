#!/usr/bin/env python3
"""Generate a 1200x675 BTC/USDT 14-day 4h candlestick chart.

Data sources, in order:
  1. https://data-api.binance.vision  (preferred: GitHub-hosted runners in the US
     may get HTTP 451 from api.binance.com)
  2. https://api.binance.com
  3. CoinGecko OHLC (4h bars when days=14)
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd
import requests
from matplotlib.patches import Rectangle
from PIL import Image

OUT_PATH = Path(__file__).resolve().parent / "btc_latest.png"
WIDTH, HEIGHT, DPI = 1200, 675, 100

BINANCE_BASES = (
    "https://data-api.binance.vision",
    "https://api.binance.com",
)
COINGECKO_OHLC = "https://api.coingecko.com/api/v3/coins/bitcoin/ohlc"
COINGECKO_PRICE = "https://api.coingecko.com/api/v3/simple/price"

TIMEOUT = 25
HEADERS = {"User-Agent": "hamster-bot-btc-chart/1.0"}

BG = "#0B0E13"
GRID = "#1B2230"
AXIS = "#8B95A5"
TEXT = "#F2F5F8"
MUTED = "#8B95A5"
UP = "#2EBD85"
DOWN = "#F0616D"
WICK_UP = "#3DDC97"
WICK_DOWN = "#FF7A84"
SEP = "#1E2533"
TAG_BG_ALPHA = 0.92

DAYS = 14
INTERVAL = "4h"


def pick_font() -> str:
    available = {f.name for f in fm.fontManager.ttflist}
    for name in ("Liberation Sans", "Noto Sans", "DejaVu Sans"):
        if name in available:
            return name
    return "DejaVu Sans"


def http_get(url: str, params: dict | None = None) -> requests.Response:
    resp = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    if resp.status_code == 451:
        raise requests.HTTPError(
            f"HTTP 451 (geo-restricted) for {url}", response=resp
        )
    resp.raise_for_status()
    return resp


def klines_to_df(rows: list) -> pd.DataFrame:
    # Binance kline: [openTime, o, h, l, c, volume, closeTime, ...]
    df = pd.DataFrame(
        rows,
        columns=[
            "open_time",
            "Open",
            "High",
            "Low",
            "Close",
            "Volume",
            "close_time",
            "q",
            "n",
            "tb",
            "tq",
            "i",
        ],
    )
    for col in ("Open", "High", "Low", "Close", "Volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    return df[["time", "Open", "High", "Low", "Close", "Volume"]].dropna()


def fetch_binance(base: str) -> tuple[pd.DataFrame, float, float, str]:
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - DAYS * 24 * 60 * 60 * 1000
    klines = http_get(
        f"{base}/api/v3/klines",
        {
            "symbol": "BTCUSDT",
            "interval": INTERVAL,
            "startTime": start_ms,
            "endTime": end_ms,
            "limit": 1000,
        },
    ).json()
    if not klines:
        raise RuntimeError(f"Empty kline response from {base}")
    ticker = http_get(
        f"{base}/api/v3/ticker/24hr", {"symbol": "BTCUSDT"}
    ).json()
    df = klines_to_df(klines)
    price = float(ticker["lastPrice"])
    change = float(ticker["priceChangePercent"])
    return df, price, change, base


def fetch_coingecko() -> tuple[pd.DataFrame, float, float, str]:
    ohlc = http_get(COINGECKO_OHLC, {"vs_currency": "usd", "days": str(DAYS)}).json()
    if not ohlc:
        raise RuntimeError("Empty OHLC response from CoinGecko")
    df = pd.DataFrame(ohlc, columns=["open_time", "Open", "High", "Low", "Close"])
    df["Volume"] = 0.0
    df["time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df = df[["time", "Open", "High", "Low", "Close", "Volume"]].dropna()
    info = http_get(
        COINGECKO_PRICE,
        {
            "ids": "bitcoin",
            "vs_currencies": "usd",
            "include_24hr_change": "true",
        },
    ).json()["bitcoin"]
    price = float(info["usd"])
    change = float(info["usd_24h_change"])
    return df, price, change, "coingecko.com"


def load_market() -> tuple[pd.DataFrame, float, float, str]:
    errors: list[str] = []
    for base in BINANCE_BASES:
        try:
            data = fetch_binance(base)
            print(f"Data source: {base}", flush=True)
            return data
        except Exception as exc:  # noqa: BLE001 — try the next source
            msg = f"{base}: {exc}"
            errors.append(msg)
            print(f"Fallback — {msg}", file=sys.stderr, flush=True)
    try:
        data = fetch_coingecko()
        print("Data source: coingecko.com", flush=True)
        return data
    except Exception as exc:  # noqa: BLE001
        errors.append(f"coingecko.com: {exc}")
        raise RuntimeError("All data sources failed:\n  " + "\n  ".join(errors)) from exc


def format_price(price: float) -> str:
    return f"${price:,.2f}"


def format_change(change: float) -> str:
    # Unicode minus so the sign has the same width as plus and looks typographic.
    sign = "+" if change >= 0 else "\u2212"
    return f"{sign}{abs(change):.2f}%"


def style_axes(ax, font: str) -> None:
    ax.set_facecolor(BG)
    ax.tick_params(colors=AXIS, labelsize=11, length=0, pad=6)
    ax.yaxis.tick_right()
    ax.yaxis.set_label_position("right")
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _p: f"{x:,.0f}"))
    ax.yaxis.grid(True, color=GRID, linewidth=0.7, linestyle="-")
    ax.xaxis.grid(False)
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_visible(False)
    for label in ax.get_xticklabels() + ax.get_yticklabels():
        label.set_fontname(font)
        label.set_color(AXIS)


def plot_candles(ax, df: pd.DataFrame) -> None:
    n = len(df)
    # Body width as a fraction of the 4h slot; wicks are a thin centre line.
    width = 0.62
    opens = df["Open"].to_numpy()
    highs = df["High"].to_numpy()
    lows = df["Low"].to_numpy()
    closes = df["Close"].to_numpy()
    xs = np.arange(n)

    for i, o, h, l, c in zip(xs, opens, highs, lows, closes):
        up = c >= o
        color = UP if up else DOWN
        wick = WICK_UP if up else WICK_DOWN
        ax.plot([i, i], [l, h], color=wick, linewidth=1.15, solid_capstyle="round", zorder=2)
        body_low = min(o, c)
        body_high = max(o, c)
        height = body_high - body_low
        if height == 0:
            # Doji: a short tick centred on the open.
            y_range = ax.get_ylim()
            # ylim not set yet; use a relative sliver later — draw a horizontal bar.
            ax.plot(
                [i - width / 2, i + width / 2],
                [o, o],
                color=color,
                linewidth=1.4,
                solid_capstyle="butt",
                zorder=3,
            )
            continue
        ax.add_patch(
            Rectangle(
                (i - width / 2, body_low),
                width,
                height,
                facecolor=color,
                edgecolor=color,
                linewidth=0.4,
                zorder=3,
                antialiased=True,
            )
        )


def x_tick_positions(df: pd.DataFrame) -> tuple[list[int], list[str]]:
    """About one label every two days, anchored on UTC midnight when present."""
    times = df["time"]
    midnights = [
        i
        for i, ts in enumerate(times)
        if ts.hour == 0 and ts.minute == 0
    ]
    if len(midnights) >= 5:
        step = max(1, len(midnights) // 7)
        chosen = midnights[::step]
        if midnights[-1] not in chosen and (n := midnights[-1] - chosen[-1]) >= step:
            chosen.append(midnights[-1])
    else:
        # Fallback: evenly spaced unique calendar dates.
        chosen = []
        last_date = None
        for i, ts in enumerate(times):
            d = ts.date()
            if d != last_date:
                chosen.append(i)
                last_date = d
        if len(chosen) > 8:
            step = max(1, len(chosen) // 7)
            chosen = chosen[::step]
    labels = [times.iloc[i].strftime("%d.%m") for i in chosen]
    return chosen, labels


def hide_colliding_yticks(fig, ax, tag) -> None:
    """Drop a y-tick label whose box overlaps the last-price tag."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    patch = tag.get_bbox_patch()
    tag_bb = (patch.get_window_extent(renderer) if patch is not None else tag.get_window_extent(renderer))
    tag_bb = tag_bb.expanded(1.2, 1.7)
    for label in ax.get_yticklabels():
        if label.get_window_extent(renderer).overlaps(tag_bb):
            label.set_visible(False)


def draw_last_price_tag(ax, price: float, change: float, font: str):
    color = UP if change >= 0 else DOWN
    ax.axhline(y=price, color=color, linewidth=0.8, linestyle=(0, (3, 3)), alpha=0.7, zorder=4)
    return ax.annotate(
        format_price(price),
        xy=(1.0, price),
        xycoords=("axes fraction", "data"),
        xytext=(8, 0),
        textcoords="offset points",
        va="center",
        ha="left",
        fontsize=9,
        fontname=font,
        fontweight="bold",
        color=BG,
        zorder=6,
        annotation_clip=False,
        bbox={
            "boxstyle": "round,pad=0.28,rounding_size=0.25",
            "facecolor": color,
            "edgecolor": "none",
            "alpha": TAG_BG_ALPHA,
        },
    )


def render(df: pd.DataFrame, price: float, change: float, source: str, out: Path) -> None:
    font = pick_font()
    plt.rcParams["font.family"] = font
    plt.rcParams["axes.unicode_minus"] = False

    fig = plt.figure(figsize=(WIDTH / DPI, HEIGHT / DPI), dpi=DPI, facecolor=BG)

    # Header band, then the candle pane.
    header = fig.add_axes((0.0, 0.78, 1.0, 0.22), facecolor=BG)
    header.set_xlim(0, 1)
    header.set_ylim(0, 1)
    header.axis("off")

    ax = fig.add_axes((0.055, 0.10, 0.80, 0.66), facecolor=BG)

    # Subtle rule under the header.
    fig.add_artist(
        plt.Line2D(
            [0.055, 0.955],
            [0.785, 0.785],
            transform=fig.transFigure,
            color=SEP,
            linewidth=0.8,
            solid_capstyle="butt",
        )
    )

    header.text(
        0.055,
        0.74,
        "BTC/USDT",
        fontsize=13,
        color=MUTED,
        fontname=font,
        fontweight="medium",
        va="center",
        ha="left",
        transform=header.transAxes,
    )
    header.text(
        0.945,
        0.74,
        "14D  ·  4H",
        fontsize=13,
        color=MUTED,
        fontname=font,
        fontweight="medium",
        va="center",
        ha="right",
        transform=header.transAxes,
    )

    price_text = header.text(
        0.055,
        0.30,
        format_price(price),
        fontsize=40,
        color=TEXT,
        fontname=font,
        fontweight="bold",
        va="center",
        ha="left",
        transform=header.transAxes,
    )
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    bb = price_text.get_window_extent(renderer=renderer)
    inv = header.transAxes.inverted()
    x_chg = inv.transform((bb.x1 + 18, bb.y0))[0]
    chg_color = UP if change >= 0 else DOWN
    header.text(
        x_chg,
        0.30,
        format_change(change),
        fontsize=26,
        color=chg_color,
        fontname=font,
        fontweight="bold",
        va="center",
        ha="left",
        transform=header.transAxes,
    )

    # Set ylim before drawing so doji slivers have context; padding 6%.
    lo = float(df["Low"].min())
    hi = float(df["High"].max())
    pad = max((hi - lo) * 0.08, price * 0.004)
    ax.set_ylim(lo - pad, hi + pad)

    plot_candles(ax, df)

    n = len(df)
    ax.set_xlim(-0.8, n - 0.2)
    ticks, labels = x_tick_positions(df)
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels)
    style_axes(ax, font)

    # Last-price tag lives in a sliver to the right of the pane so it is not clipped.
    tag = draw_last_price_tag(ax, price, change, font)
    hide_colliding_yticks(fig, ax, tag)
    ax.set_xlim(-0.8, n - 0.2)

    fig.set_size_inches(WIDTH / DPI, HEIGHT / DPI)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=DPI, facecolor=BG, edgecolor="none", pad_inches=0)
    plt.close(fig)

    with Image.open(out) as im:
        if im.size != (WIDTH, HEIGHT):
            # Force the exact pixel size without changing composition if a
            # backend rounded the canvas; should be a no-op in normal runs.
            im.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(out, "PNG")
            with Image.open(out) as im2:
                size = im2.size
        else:
            size = im.size
    if size != (WIDTH, HEIGHT):
        raise RuntimeError(f"PNG size is {size}, expected {(WIDTH, HEIGHT)}")
    print(f"Price: {format_price(price)}  24h: {format_change(change)}", flush=True)
    print(f"Saved: {out} {size[0]}x{size[1]}  candles={len(df)}  source={source}", flush=True)


def main() -> int:
    df, price, change, source = load_market()
    if len(df) < 20:
        raise RuntimeError(f"Not enough candles: {len(df)}")
    render(df, price, change, source, OUT_PATH)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 — surface a clean failure to CI
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
