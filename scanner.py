import json
import math
import os
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple
import urllib.request

WITA = timezone(timedelta(hours=8))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PerpScanner/2.3)",
    "Accept": "application/json",
}


def fetch_json(url: str, timeout: int = 12) -> Optional[Any]:
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            return json.loads(raw)
    except Exception:
        return None


def safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        f = float(val)
        return f if math.isfinite(f) else default
    except Exception:
        return default


def normalize_base_symbol(raw_symbol: str) -> str:
    s = raw_symbol.upper().strip()
    for suffix in ["-USDT-SWAP", "_USDT", "-USDT", "USDTM", "USDT", "-PERP", "PERP"]:
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return "".join(ch for ch in s if ch.isalnum())


def load_previous_signals(path: str = "signals.json") -> Dict[str, Dict[str, Any]]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return {}
        prev_map: Dict[str, Dict[str, Any]] = {}
        for row in data:
            if isinstance(row, dict) and row.get("symbol"):
                prev_map[str(row["symbol"]).upper()] = row
        return prev_map
    except Exception:
        return {}


def fetch_okx_perp() -> Dict[str, Dict[str, Any]]:
    data = fetch_json("https://www.okx.com/api/v5/market/tickers?instType=SWAP")
    result: Dict[str, Dict[str, Any]] = {}
    if not data or "data" not in data:
        return result

    for item in data["data"]:
        inst_id = item.get("instId", "")
        if not inst_id.endswith("-USDT-SWAP"):
            continue
        base = normalize_base_symbol(inst_id)
        if not base:
            continue
        last = safe_float(item.get("last"))
        open24 = safe_float(item.get("open24h"), last)
        high24 = safe_float(item.get("high24h"), last)
        low24 = safe_float(item.get("low24h"), last)
        vol_ccy = safe_float(item.get("volCcy24h")) * last
        bid = safe_float(item.get("bidPx"), last)
        ask = safe_float(item.get("askPx"), last)
        if last <= 0:
            continue
        chg_pct = ((last - open24) / open24 * 100.0) if open24 > 0 else 0.0
        range_pct = ((high24 - low24) / last * 100.0) if last > 0 else 0.0
        spread_pct = ((ask - bid) / last * 100.0) if (last > 0 and ask >= bid > 0) else 0.0
        result[base] = {
            "price": last,
            "chg_pct": chg_pct,
            "range_pct": range_pct,
            "vol_usdt": vol_ccy,
            "spread_pct": spread_pct,
        }
    return result


def fetch_okx_funding_map(top_bases: List[str]) -> Dict[str, float]:
    funding_map: Dict[str, float] = {}
    for base in top_bases:
        url = f"https://www.okx.com/api/v5/public/funding-rate?instId={base}-USDT-SWAP"
        res = fetch_json(url, timeout=8)
        if res and res.get("data"):
            fr = safe_float(res["data"][0].get("fundingRate"), 0.0) * 100.0
            funding_map[base] = fr
        time.sleep(0.05)
    return funding_map


def fetch_okx_oi_map(top_bases: List[str], perp_prices: Dict[str, float]) -> Dict[str, float]:
    oi_map: Dict[str, float] = {}
    for base in top_bases:
        px = perp_prices.get(base, 0.0)
        if px <= 0:
            continue
        url = f"https://www.okx.com/api/v5/public/open-interest?instId={base}-USDT-SWAP"
        res = fetch_json(url, timeout=8)
        if res and res.get("data"):
            row = res["data"][0]
            oi_ccy = safe_float(row.get("oiCcy"))
            oi_usd = safe_float(row.get("oiUsd"))
            if oi_usd > 0:
                oi_map[base] = oi_usd
            elif oi_ccy > 0:
                oi_map[base] = oi_ccy * px
        time.sleep(0.05)
    return oi_map


def fetch_okx_orderbook_obi(top_bases: List[str]) -> Dict[str, float]:
    obi_map: Dict[str, float] = {}
    for base in top_bases:
        url = f"https://www.okx.com/api/v5/market/books?instId={base}-USDT-SWAP&sz=20"
        res = fetch_json(url, timeout=8)
        if res and res.get("data"):
            book = res["data"][0]
            bids = book.get("bids", [])
            asks = book.get("asks", [])
            bid_notional = sum(safe_float(b[0]) * safe_float(b[1]) for b in bids if len(b) >= 2)
            ask_notional = sum(safe_float(a[0]) * safe_float(a[1]) for a in asks if len(a) >= 2)
            total = bid_notional + ask_notional
            if total > 0:
                obi_map[base] = round((bid_notional - ask_notional) / total, 3)
        time.sleep(0.05)
    return obi_map


def _classify_wick(candle: List[Any]) -> str:
    o_px = safe_float(candle[1])
    h_px = safe_float(candle[2])
    l_px = safe_float(candle[3])
    c_px = safe_float(candle[4])
    total_range = max(h_px - l_px, 1e-12)
    body_top = max(o_px, c_px)
    body_bot = min(o_px, c_px)
    upper_wick_ratio = (h_px - body_top) / total_range
    lower_wick_ratio = (body_bot - l_px) / total_range

    if upper_wick_ratio >= 0.45:
        return "Upper Wick Rejection"
    if lower_wick_ratio >= 0.45:
        return "Lower Wick Support"
    return "Normal Candle"


def fetch_okx_candle_wick(top_bases: List[str]) -> Dict[str, str]:
    """
    Mengevaluasi 2 candle 15m tertutup terakhir (confirm == "1") agar sinyal wick
    lebih stabil dan tidak gampang berubah akibat noise sesaat.
    """
    wick_map: Dict[str, str] = {}
    for base in top_bases:
        url = f"https://www.okx.com/api/v5/market/candles?instId={base}-USDT-SWAP&bar=15m&limit=5"
        res = fetch_json(url, timeout=8)
        if res and res.get("data") and len(res["data"]) > 0:
            closed = [c for c in res["data"] if len(c) >= 9 and str(c[8]) == "1"]
            if len(closed) >= 2:
                w1 = _classify_wick(closed[0])
                w2 = _classify_wick(closed[1])
                if w1 == "Upper Wick Rejection" and w2 == "Upper Wick Rejection":
                    wick_map[base] = "Double Upper Wick (Distribusi)"
                elif w1 == "Lower Wick Support" and w2 == "Lower Wick Support":
                    wick_map[base] = "Double Lower Wick (Support)"
                else:
                    wick_map[base] = w1
            elif len(closed) == 1:
                wick_map[base] = _classify_wick(closed[0])
            else:
                fallback = res["data"][min(1, len(res["data"]) - 1)]
                wick_map[base] = _classify_wick(fallback)
        time.sleep(0.05)
    return wick_map


def fetch_kucoin_perp() -> Dict[str, Dict[str, Any]]:
    data = fetch_json("https://api-futures.kucoin.com/api/v1/contracts/active")
    result: Dict[str, Dict[str, Any]] = {}
    if not data or "data" not in data:
        return result

    for item in data["data"]:
        sym = item.get("symbol", "")
        if not sym.endswith("USDTM"):
            continue
        base = normalize_base_symbol(sym)
        if not base:
            continue
        last = safe_float(item.get("lastTradePrice"))
        mark = safe_float(item.get("markPrice"), last)
        index_px = safe_float(item.get("indexPrice"), mark)
        chg_pct = safe_float(item.get("priceChgPct")) * 100.0
        vol_usdt = safe_float(item.get("turnoverOf24h"))
        fr = safe_float(item.get("fundingFeeRate")) * 100.0
        if last <= 0:
            continue
        result[base] = {
            "price": last,
            "index_price": index_px,
            "chg_pct": chg_pct,
            "vol_usdt": vol_usdt,
            "funding_pct": fr,
        }
    return result


def fetch_coingecko_spot() -> Dict[str, Dict[str, Any]]:
    url = (
        "https://api.coingecko.com/api/v3/coins/markets"
        "?vs_currency=usd&order=volume_desc&per_page=150&page=1&sparkline=false"
    )
    data = fetch_json(url)
    result: Dict[str, Dict[str, Any]] = {}
    if not isinstance(data, list):
        return result

    for item in data:
        base = normalize_base_symbol(item.get("symbol", ""))
        if not base or base in result:
            continue
        price = safe_float(item.get("current_price"))
        chg_pct = safe_float(item.get("price_change_percentage_24h"))
        vol = safe_float(item.get("total_volume"))
        mcap = safe_float(item.get("market_cap"))
        if price > 0:
            result[base] = {
                "price": price,
                "chg_pct": chg_pct,
                "vol_usdt": vol,
                "mcap": mcap,
            }
    return result


def fetch_geckoterminal_trending() -> Dict[str, Dict[str, Any]]:
    data = fetch_json("https://api.geckoterminal.com/api/v2/networks/trending_pools?page=1")
    result: Dict[str, Dict[str, Any]] = {}
    if not data or "data" not in data:
        return result

    for pool in data["data"]:
        attrs = pool.get("attributes", {})
        name = attrs.get("name", "")
        base_raw = name.split("/")[0].strip() if "/" in name else name
        base = normalize_base_symbol(base_raw)
        if not base:
            continue
        price = safe_float(attrs.get("base_token_price_usd"))
        chg_obj = attrs.get("price_change_percentage", {}) or {}
        chg_h1 = safe_float(chg_obj.get("h1"))
        chg_h24 = safe_float(chg_obj.get("h24"))
        vol_obj = attrs.get("volume_usd", {}) or {}
        vol_h1 = safe_float(vol_obj.get("h1"))
        vol_h24 = safe_float(vol_obj.get("h24"))
        liq = safe_float(attrs.get("reserve_in_usd"))
        avg_h1 = (vol_h24 / 24.0) if vol_h24 > 0 else 0.0
        vol_ratio = (vol_h1 / avg_h1) if avg_h1 > 0 else 1.0
        result[base] = {
            "price": price,
            "chg_h1": chg_h1,
            "chg_h24": chg_h24,
            "vol_h1": vol_h1,
            "vol_h24": vol_h24,
            "vol_ratio": vol_ratio,
            "liquidity": liq,
        }
    return result


def evaluate_market_condition(
    side: str,
    legacy_score: float,
    sources: List[str],
    entry: float,
    sl: float,
    tp1: float,
    tp2: float,
    funding_pct: float,
    spot_perp_gap_pct: float,
    volume_ratio: float,
    spread_pct: float,
    chg_pct: float,
    obi: float,
    wick_signal: str,
    oi_change_pct: float,
    has_spot_ref: bool,
) -> Dict[str, Any]:
    source_count = len(sources)
    risk_dist = abs(entry - sl)
    reward1_dist = abs(tp1 - entry)
    reward2_dist = abs(tp2 - entry)
    sl_pct = (risk_dist / entry * 100.0) if entry > 0 else 999.0
    rr1 = (reward1_dist / risk_dist) if risk_dist > 0 else 0.0
    rr2 = (reward2_dist / risk_dist) if risk_dist > 0 else 0.0

    # 1. Likuiditas, spread & OBI (maks 20)
    obi_aligned = (side == "LONG" and obi >= -0.15) or (side == "SHORT" and obi <= 0.15)
    if spread_pct <= 0.15 and obi_aligned:
        liq_pts = 20.0
    elif spread_pct <= 0.45:
        liq_pts = 15.0
    elif spread_pct <= 0.90:
        liq_pts = 9.0
    else:
        liq_pts = 3.0

    # 2. Struktur RR & Candlestick Wick (maks 20)
    has_upper_wick = "Upper Wick" in wick_signal
    has_lower_wick = "Lower Wick" in wick_signal
    wick_conflict = (side == "LONG" and has_upper_wick) or (side == "SHORT" and has_lower_wick)

    if rr1 >= 1.5 and 2.5 <= sl_pct <= 16.0 and not wick_conflict:
        struct_pts = 20.0
    elif rr1 >= 1.3 and sl_pct <= 20.0 and not wick_conflict:
        struct_pts = 15.0
    elif rr1 >= 1.1:
        struct_pts = 10.0
    else:
        struct_pts = 3.0

    # 3. Volume & ekspansi transaksi (maks 15)
    if volume_ratio >= 3.0:
        vol_pts = 15.0
    elif volume_ratio >= 1.8:
        vol_pts = 12.0
    elif volume_ratio >= 1.1:
        vol_pts = 9.0
    else:
        vol_pts = 5.0

    # 4. Funding Rate & OI dynamics (maks 15)
    crowded_long = side == "LONG" and funding_pct >= 0.08
    crowded_short = side == "SHORT" and funding_pct <= -0.08
    short_covering_risk = side == "LONG" and chg_pct > 10.0 and oi_change_pct < -3.0
    oi_supports_move = oi_change_pct >= -1.0

    if crowded_long or crowded_short or short_covering_risk:
        deriv_pts = 4.0
    elif abs(funding_pct) <= 0.04 and oi_supports_move:
        deriv_pts = 15.0
    elif oi_supports_move:
        deriv_pts = 12.0
    else:
        deriv_pts = 8.0

    # 5. Konfirmasi spot & multi-exchange (maks 15)
    abs_gap = abs(spot_perp_gap_pct)
    fake_pump_suspected = side == "LONG" and spot_perp_gap_pct > 6.0 and chg_pct > 15.0
    if fake_pump_suspected:
        conf_pts = 3.0
    elif source_count >= 6 and abs_gap <= 2.5 and has_spot_ref:
        conf_pts = 15.0
    elif source_count >= 4 and abs_gap <= 5.0:
        conf_pts = 11.0
    else:
        conf_pts = 6.0

    # 6. Screening & konfluensi (maks 15)
    screen_pts = 15.0 if legacy_score >= 280.0 else (11.0 if legacy_score >= 200.0 else 6.0)

    market_score = round(
        min(100.0, liq_pts + struct_pts + vol_pts + deriv_pts + conf_pts + screen_pts), 1
    )

    warnings: List[str] = []
    if spread_pct > 1.0:
        warnings.append(f"NO TRADE: Spread lebar ({spread_pct:.2f}%)")
    if fake_pump_suspected:
        warnings.append(f"NO TRADE: Indikasi fake pump (gap spot {spot_perp_gap_pct:+.1f}%)")
    elif abs_gap > 5.0:
        warnings.append(f"Spot tertinggal (gap {spot_perp_gap_pct:+.1f}%)")
    if crowded_long:
        warnings.append(f"Funding tinggi ({funding_pct:+.3f}%), rawan long squeeze")
    if crowded_short:
        warnings.append(f"Funding negatif ({funding_pct:+.3f}%), rawan short squeeze")
    if short_covering_risk:
        warnings.append(f"OI turun ({oi_change_pct:+.1f}%) saat naik, rawan short covering")
    if wick_conflict:
        warnings.append(f"{wick_signal} melawan arah {side}")
    if abs(chg_pct) > 50.0:
        warnings.append(f"NO TRADE: Pergerakan ekstrem ({chg_pct:+.1f}%)")
    if sl_pct > 22.0:
        warnings.append(f"Volatilitas ekstrem (SL {sl_pct:.1f}%)")

    if abs(chg_pct) >= 35.0 and (crowded_long or fake_pump_suspected or has_upper_wick):
        market_phase = "Distribution / Overextended"
    elif abs(chg_pct) >= 12.0 and volume_ratio >= 1.5 and oi_change_pct >= -1.0:
        market_phase = "Markup / Momentum"
    elif side == "SHORT" and chg_pct < -8.0:
        market_phase = "Markdown / Breakdown"
    else:
        market_phase = "Accumulation / Early Move"

    if warnings or rr1 < 1.1 or market_score < 65.0 or source_count < 4:
        label = "SIGNAL MELEMAH"
        note = warnings[0] if warnings else f"Skor pasar {market_score}/100 • RR1 {rr1:.2f}"
    elif market_score >= 78.0 and source_count >= 5 and rr1 >= 1.5 and not warnings:
        label = "SIGNAL KUAT"
        note = f"Score {market_score}/100 • RR1 {rr1:.2f} • OBI {obi:+.2f}"
    else:
        label = "CUKUP KUAT"
        note = f"Score {market_score}/100 • RR1 {rr1:.2f} • OBI {obi:+.2f}"

    return {
        "market_score": market_score,
        "funding_rate": round(funding_pct, 4),
        "spot_perp_gap_pct": round(spot_perp_gap_pct, 2),
        "volume_ratio": round(volume_ratio, 2),
        "spread_pct": round(spread_pct, 3),
        "obi": round(obi, 3),
        "oi_change_pct": round(oi_change_pct, 2),
        "rr1": round(rr1, 2),
        "rr2": round(rr2, 2),
        "wick_signal": wick_signal,
        "market_phase": market_phase,
        "strength_label": label,
        "strength_note": note,
    }


def build_signals() -> List[Dict[str, Any]]:
    prev_map = load_previous_signals("signals.json")
    okx = fetch_okx_perp()
    kucoin = fetch_kucoin_perp()
    cg = fetch_coingecko_spot()
    gt = fetch_geckoterminal_trending()

    all_bases = set(okx.keys()) | set(kucoin.keys())

    pre_scored: List[Tuple[float, str]] = []
    for base in all_bases:
        o = okx.get(base)
        k = kucoin.get(base)
        perp_price = o["price"] if o else k["price"]
        if perp_price <= 0:
            continue
        chg_pct = o["chg_pct"] if o else k["chg_pct"]
        vol_usdt = (o["vol_usdt"] if o else 0.0) + (k["vol_usdt"] if k else 0.0)
        if vol_usdt < 250_000 or abs(chg_pct) < 5.0:
            continue
        confluence_bonus = (
            (25.0 if o and k else 0.0)
            + (15.0 if base in cg else 0.0)
            + (15.0 if base in gt else 0.0)
        )
        rank_score = abs(chg_pct) * 1.4 + math.log10(max(vol_usdt, 10.0)) * 8.0 + confluence_bonus
        pre_scored.append((rank_score, base))

    pre_scored.sort(key=lambda x: x[0], reverse=True)
    detail_bases = [b for _, b in pre_scored[:20]]
    perp_prices = {b: (okx[b]["price"] if b in okx else kucoin[b]["price"]) for b in detail_bases}

    okx_fr_map = fetch_okx_funding_map(detail_bases)
    okx_obi_map = fetch_okx_orderbook_obi(detail_bases)
    okx_wick_map = fetch_okx_candle_wick(detail_bases)
    okx_oi_map = fetch_okx_oi_map(detail_bases, perp_prices)

    now_wita = datetime.now(WITA)
    generated_at = now_wita.strftime("%H:%M:%S")
    generated_at_iso = now_wita.isoformat()

    candidates: List[Dict[str, Any]] = []

    for _, base in pre_scored:
        o = okx.get(base)
        k = kucoin.get(base)
        c = cg.get(base)
        g = gt.get(base)

        perp_price = o["price"] if o else k["price"]
        chg_pct = o["chg_pct"] if o else k["chg_pct"]
        vol_usdt = (o["vol_usdt"] if o else 0.0) + (k["vol_usdt"] if k else 0.0)

        side = "LONG" if chg_pct >= 0 else "SHORT"
        sources: List[str] = []
        score = 0.0

        if o:
            sources.append("OKX-Perp")
            score += 45.0
        if k:
            sources.append("KuCoin-Perp")
            score += 45.0
        if c:
            sources.append("CoinGecko")
            score += 35.0
        if g:
            sources.append("GeckoTerminal")
            score += 35.0

        if abs(chg_pct) >= 7.0:
            sources.append("TV-EMA")
            score += 40.0
        if vol_usdt >= 1_500_000:
            sources.append("PerpScreen")
            score += 45.0
        if (o and k) or (g and g.get("vol_ratio", 1.0) >= 1.5):
            sources.append("Velo-Flow")
            score += 40.0
        if g or (c and c.get("vol_usdt", 0.0) >= 2_000_000):
            sources.append("DEXTools")
            score += 35.0
        if (c and c.get("mcap", 0.0) > 0) or (g and g.get("liquidity", 0.0) >= 50_000):
            sources.append("Bubblemaps-Check")
            score += 36.0

        abs_chg = abs(chg_pct)
        if 8.0 <= abs_chg <= 35.0:
            score += 20.0
        elif abs_chg > 50.0:
            score -= 25.0

        spot_price = 0.0
        has_spot_ref = False
        if c and c.get("price", 0.0) > 0:
            spot_price = c["price"]
            has_spot_ref = True
        elif k and k.get("index_price", 0.0) > 0:
            spot_price = k["index_price"]
            has_spot_ref = True

        spot_perp_gap_pct = (
            ((perp_price - spot_price) / spot_price * 100.0) if spot_price > 0 else 0.0
        )
        funding_pct = okx_fr_map.get(base, k["funding_pct"] if k else 0.0)
        obi = okx_obi_map.get(base, 0.0)
        wick_signal = okx_wick_map.get(base, "Normal Candle")

        symbol_str = f"{base}USDT"
        prev_row = prev_map.get(symbol_str, {})
        prev_oi_usd = safe_float(prev_row.get("oi_usd"), 0.0)
        curr_oi_usd = okx_oi_map.get(base, prev_oi_usd)
        oi_change_pct = (
            ((curr_oi_usd - prev_oi_usd) / prev_oi_usd * 100.0)
            if (prev_oi_usd > 0 and curr_oi_usd > 0)
            else 0.0
        )

        if g and g.get("vol_ratio", 0.0) > 0:
            volume_ratio = g["vol_ratio"]
        else:
            volume_ratio = min(8.0, max(1.0, abs_chg / 8.0))

        spread_pct = o["spread_pct"] if o else 0.12
        range_pct = o["range_pct"] if o else max(8.0, min(28.0, abs_chg * 0.85))

        sl_ratio = min(0.16, max(0.06, (range_pct / 100.0) * 0.42))
        if side == "LONG":
            entry = perp_price
            sl = entry * (1.0 - sl_ratio)
            tp1 = entry * (1.0 + sl_ratio * 1.55)
            tp2 = entry * (1.0 + sl_ratio * 2.50)
        else:
            entry = perp_price
            sl = entry * (1.0 + sl_ratio)
            tp1 = entry * (1.0 - sl_ratio * 1.55)
            tp2 = entry * (1.0 - sl_ratio * 2.50)

        market_eval = evaluate_market_condition(
            side=side,
            legacy_score=score,
            sources=sources,
            entry=entry,
            sl=sl,
            tp1=tp1,
            tp2=tp2,
            funding_pct=funding_pct,
            spot_perp_gap_pct=spot_perp_gap_pct,
            volume_ratio=volume_ratio,
            spread_pct=spread_pct,
            chg_pct=chg_pct,
            obi=obi,
            wick_signal=wick_signal,
            oi_change_pct=oi_change_pct,
            has_spot_ref=has_spot_ref,
        )

        candidates.append(
            {
                "symbol": symbol_str,
                "side": side,
                "score": round(score, 2),
                "sources": "+".join(sources),
                "entry": round(entry, 6),
                "sl": round(sl, 6),
                "tp1": round(tp1, 6),
                "tp2": round(tp2, 6),
                "generated_at": generated_at,
                "generated_at_iso": generated_at_iso,
                "oi_usd": round(curr_oi_usd, 2),
                **market_eval,
            }
        )

    candidates.sort(key=lambda x: (x["market_score"], x["score"]), reverse=True)
    return candidates[:15]


def main() -> None:
    signals = build_signals()
    with open("signals.json", "w", encoding="utf-8") as f:
        json.dump(signals, f, indent=2)
    print(f"Updated signals.json with {len(signals)} signals.")


if __name__ == "__main__":
    main()
