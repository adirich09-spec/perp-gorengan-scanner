import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ_WITA = timezone(timedelta(hours=8))
OUTPUT_PATH = Path("signals.json")


def build_signal_record(
    symbol: str,
    side: str,
    score: float,
    sources: str,
    entry: float,
    sl: float,
    tp1: float,
    tp2: float,
    generated_at_str: str,
    generated_at_iso: str,
) -> dict:
    return {
        "symbol": symbol.upper(),
        "side": side.upper(),
        "score": round(float(score), 2),
        "sources": sources,
        "entry": float(entry),
        "sl": float(sl),
        "tp1": float(tp1),
        "tp2": float(tp2),
        "generated_at": generated_at_str,
        "generated_at_iso": generated_at_iso,
    }


def save_signals(signals: list[dict], output_file: Path = OUTPUT_PATH) -> None:
    sorted_signals = sorted(signals, key=lambda item: item.get("score", 0.0), reverse=True)
    output_file.write_text(
        json.dumps(sorted_signals, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def run_scanner() -> None:
    now_wita = datetime.now(TZ_WITA)
    generated_at_str = now_wita.strftime("%H:%M:%S")
    generated_at_iso = now_wita.isoformat()

    # Ganti bagian ini dengan hasil scan multi-sumber (OKX, KuCoin, CoinGecko, CoinPaprika) Anda
    raw_candidates = [
        {
            "symbol": "RIVERUSDT",
            "side": "LONG",
            "score": 257.05,
            "sources": "OKX-Perp+KuCoin-Perp+CoinGecko",
            "entry": 1.1863,
            "sl": 0.978904,
            "tp1": 1.497394,
            "tp2": 1.70479,
        },
        {
            "symbol": "SANCUSDT",
            "side": "LONG",
            "score": 145.21,
            "sources": "CoinGecko",
            "entry": 0.072718,
            "sl": 0.063563,
            "tp1": 0.086451,
            "tp2": 0.095606,
        },
    ]

    formatted_signals = [
        build_signal_record(
            symbol=item["symbol"],
            side=item["side"],
            score=item["score"],
            sources=item["sources"],
            entry=item["entry"],
            sl=item["sl"],
            tp1=item["tp1"],
            tp2=item["tp2"],
            generated_at_str=generated_at_str,
            generated_at_iso=generated_at_iso,
        )
        for item in raw_candidates
    ]

    save_signals(formatted_signals)


if __name__ == "__main__":
    run_scanner()
