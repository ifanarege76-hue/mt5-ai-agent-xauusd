"""Gemini API structured trading analyst with safe local fallback."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from .config import AppConfig

VALID_ACTIONS = {"BUY", "SELL", "HOLD"}


@dataclass
class AIDecision:
    action: str
    entry: float
    stop_loss: float
    take_profit: float
    confidence: float
    reasoning: str
    ai_source: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "entry": round(self.entry, 2),
            "stop_loss": round(self.stop_loss, 2),
            "take_profit": round(self.take_profit, 2),
            "confidence": round(self.confidence, 3),
            "reasoning": self.reasoning,
            "ai_source": self.ai_source,
        }


def build_prompt(snapshot: dict[str, Any], risk_params: dict[str, Any]) -> str:
    """Create a concise, disciplined XAUUSD trading prompt in Indonesian."""
    compact_snapshot = {k: v for k, v in snapshot.items() if k != "overlays"}
    return (
        "Anda adalah analis trading XAUUSD (Gold) yang konservatif dan disiplin untuk akun Demo MT5.\n"
        "Tugas Anda: analisis snapshot teknikal berikut dan keluarkan tepat SATU keputusan JSON terstruktur.\n\n"
        "Aturan wajib:\n"
        "1. Hanya berikan BUY atau SELL jika ada konfluensi tren, momentum RSI/MACD, dan ruang ke support/resistance.\n"
        "2. Jika kondisi sideways/tidak jelas/risiko tinggi, WAJIB pilih HOLD.\n"
        "3. Setiap sinyal BUY harus memiliki stop_loss < entry < take_profit.\n"
        "4. Setiap sinyal SELL harus memiliki take_profit < entry < stop_loss.\n"
        f"5. Usahakan rasio Risk/Reward minimal {risk_params.get('min_rr_ratio', 1.5)}.\n"
        "6. Gunakan ATR14 sebagai patokan jarak SL/TP yang realistis (mis. SL 1.2–1.8x ATR).\n"
        "7. Tulis 'reasoning' singkat (2-3 kalimat padat) dalam Bahasa Indonesia.\n\n"
        f"Snapshot pasar:\n{json.dumps(compact_snapshot, ensure_ascii=False)}"
    )


def parse_decision_payload(raw_text: str, current_price: float, ai_source: str) -> AIDecision:
    """Parse and sanitize JSON response returned by Gemini."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()

    data = json.loads(cleaned)
    action = str(data.get("action", "HOLD")).upper().strip()
    if action not in VALID_ACTIONS:
        action = "HOLD"

    entry = float(data.get("entry") or current_price)
    stop_loss = float(data.get("stop_loss") or 0.0)
    take_profit = float(data.get("take_profit") or 0.0)
    confidence = float(data.get("confidence", 0.0))
    confidence = max(0.0, min(1.0, confidence))
    reasoning = str(data.get("reasoning", "")).strip() or "Tidak ada penjelasan tambahan."

    if action == "HOLD":
        stop_loss = 0.0
        take_profit = 0.0

    return AIDecision(
        action=action,
        entry=round(entry, 2),
        stop_loss=round(stop_loss, 2),
        take_profit=round(take_profit, 2),
        confidence=round(confidence, 3),
        reasoning=reasoning,
        ai_source=ai_source,
    )


def fallback_technical_analysis(snapshot: dict[str, Any], min_rr: float = 1.5, reason_prefix: str = "") -> AIDecision:
    """Deterministic indicator-based fallback when Gemini API key is not configured."""
    price = float(snapshot["price"])
    e20 = float(snapshot["ema20"])
    e50 = float(snapshot["ema50"])
    rsi = float(snapshot["rsi14"])
    atr = max(float(snapshot["atr14"]), 1.5)
    macd_hist = snapshot.get("macd", {}).get("histogram")
    macd_hist_val = float(macd_hist) if macd_hist is not None else 0.0

    sl_dist = round(max(atr * 1.4, 2.0), 2)
    tp_dist = round(sl_dist * max(min_rr, 1.8), 2)

    prefix = f"{reason_prefix} " if reason_prefix else ""

    if price > e20 and e20 >= e50 and 42 <= rsi <= 68 and macd_hist_val >= 0:
        return AIDecision(
            action="BUY",
            entry=round(price, 2),
            stop_loss=round(price - sl_dist, 2),
            take_profit=round(price + tp_dist, 2),
            confidence=0.72,
            reasoning=(
                f"{prefix}Struktur bullish terkonfirmasi (harga {price:.2f} > EMA20 {e20:.2f} >= EMA50 {e50:.2f}) "
                f"dengan RSI {rsi:.1f} masih punya ruang naik dan histogram MACD positif. "
                f"SL ditempatkan 1.4×ATR ({sl_dist:.2f}) dengan TP rasio ~1:{tp_dist/sl_dist:.1f}."
            ),
            ai_source="FALLBACK TEKNIKAL",
        )

    if price < e20 and e20 <= e50 and 32 <= rsi <= 58 and macd_hist_val <= 0:
        return AIDecision(
            action="SELL",
            entry=round(price, 2),
            stop_loss=round(price + sl_dist, 2),
            take_profit=round(price - tp_dist, 2),
            confidence=0.72,
            reasoning=(
                f"{prefix}Struktur bearish terkonfirmasi (harga {price:.2f} < EMA20 {e20:.2f} <= EMA50 {e50:.2f}) "
                f"dengan RSI {rsi:.1f} dan histogram MACD negatif. "
                f"SL ditempatkan 1.4×ATR ({sl_dist:.2f}) dengan TP rasio ~1:{tp_dist/sl_dist:.1f}."
            ),
            ai_source="FALLBACK TEKNIKAL",
        )

    return AIDecision(
        action="HOLD",
        entry=round(price, 2),
        stop_loss=0.0,
        take_profit=0.0,
        confidence=0.45,
        reasoning=(
            f"{prefix}Kondisi belum selaras: harga {price:.2f}, EMA20 {e20:.2f}, EMA50 {e50:.2f}, "
            f"RSI {rsi:.1f}, MACD hist {macd_hist_val:.3f}. Lebih aman menunggu konfirmasi breakout atau pullback."
        ),
        ai_source="FALLBACK TEKNIKAL",
    )


class GeminiTradingAgent:
    """Calls Gemini REST API with JSON schema enforcement."""

    def __init__(self, config: AppConfig):
        self.config = config

    def analyze(self, snapshot: dict[str, Any], risk_params: dict[str, Any]) -> AIDecision:
        if not self.config.has_gemini:
            return fallback_technical_analysis(
                snapshot,
                min_rr=float(risk_params.get("min_rr_ratio", 1.5)),
                reason_prefix="[Mode Fallback: GEMINI_API_KEY belum diatur]",
            )

        prompt = build_prompt(snapshot, risk_params)
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.config.gemini_model}:generateContent?key={self.config.gemini_api_key}"
        )
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "enum": ["BUY", "SELL", "HOLD"]},
                        "entry": {"type": "NUMBER"},
                        "stop_loss": {"type": "NUMBER"},
                        "take_profit": {"type": "NUMBER"},
                        "confidence": {"type": "NUMBER"},
                        "reasoning": {"type": "STRING"},
                    },
                    "required": ["action", "entry", "stop_loss", "take_profit", "confidence", "reasoning"],
                },
            },
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            text = payload["candidates"][0]["content"]["parts"][0]["text"]
            return parse_decision_payload(text, float(snapshot["price"]), f"GEMINI ({self.config.gemini_model})")
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError, json.JSONDecodeError) as exc:
            return fallback_technical_analysis(
                snapshot,
                min_rr=float(risk_params.get("min_rr_ratio", 1.5)),
                reason_prefix=f"[Gemini gagal: {type(exc).__name__}]",
            )
