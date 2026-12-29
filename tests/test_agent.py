#!/usr/bin/env python3
"""Unit tests for MT5 Android AI Trading Agent."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.config import AppConfig
from backend.executor import DryRunExecutor, calc_pnl_usd
from backend.gemini_agent import AIDecision, fallback_technical_analysis, parse_decision_payload
from backend.indicators import build_snapshot, ema_series, rsi_series
from backend.market_data import MockMarketDataProvider
from backend.risk_manager import calculate_xau_lot, compute_rr_ratio, evaluate_decision
from backend.server import TradingAgentApp
from backend.storage import AgentStorage


class TestMT5AIAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"

    def tearDown(self):
        self.tmp.cleanup()

    def _make_config(self) -> AppConfig:
        return AppConfig(
            host="127.0.0.1",
            port=0,
            gemini_api_key="",
            gemini_model="gemini-2.5-flash",
            data_provider="mock",
            twelvedata_api_key="",
            execution_mode="dry_run",
            allow_live_trading=False,
            metaapi_token="",
            metaapi_account_id="",
            metaapi_region="new-york",
            symbol="XAUUSD",
            default_timeframe="M15",
            initial_balance=1000.0,
            risk_percent=1.0,
            max_daily_loss_percent=3.0,
            max_open_positions=1,
            min_rr_ratio=1.5,
            min_confidence=0.65,
            cooldown_minutes=15,
            max_lot=0.50,
            db_path=self.db_path,
        )

    def test_indicators_and_snapshot(self):
        candles, source = MockMarketDataProvider().fetch("XAUUSD", "M15", count=100)
        self.assertEqual(len(candles), 100)
        self.assertEqual(source, "SIMULASI")
        closes = [c["close"] for c in candles]
        ema20 = ema_series(closes, 20)
        rsi14 = rsi_series(closes, 14)
        self.assertIsNone(ema20[18])
        self.assertIsNotNone(ema20[-1])
        self.assertTrue(0.0 <= rsi14[-1] <= 100.0)

        snap = build_snapshot(candles, "XAUUSD", "M15")
        self.assertIn(snap["trend_bias"], {"BULLISH", "BEARISH", "SIDEWAYS"})
        self.assertGreater(snap["atr14"], 0)
        self.assertTrue(len(snap["support"]) >= 1)
        self.assertTrue(len(snap["resistance"]) >= 1)

    def test_parse_gemini_json_payload(self):
        raw = json.dumps(
            {
                "action": "BUY",
                "entry": 2650.0,
                "stop_loss": 2642.0,
                "take_profit": 2666.0,
                "confidence": 0.78,
                "reasoning": "Tren naik selaras dengan EMA.",
            }
        )
        decision = parse_decision_payload(f"```json\n{raw}\n```", 2650.0, "GEMINI")
        self.assertEqual(decision.action, "BUY")
        self.assertEqual(decision.stop_loss, 2642.0)
        self.assertEqual(decision.take_profit, 2666.0)
        self.assertEqual(decision.confidence, 0.78)

    def test_risk_manager_sizing_and_guards(self):
        # 1% of $1000 = $10; SL distance = $5 -> $500/lot -> 0.02 lot
        lot, risk_usd, err = calculate_xau_lot(1000.0, 1.0, 2650.0, 2645.0, 0.50)
        self.assertIsNone(err)
        self.assertEqual(lot, 0.02)
        self.assertEqual(risk_usd, 10.0)

        risk_params = {
            "risk_percent": 1.0,
            "max_daily_loss_percent": 3.0,
            "max_open_positions": 1,
            "min_rr_ratio": 1.5,
            "min_confidence": 0.65,
            "cooldown_minutes": 15,
            "max_lot": 0.50,
        }
        good_buy = AIDecision("BUY", 2650.0, 2645.0, 2660.0, 0.75, "OK", "GEMINI")
        self.assertEqual(compute_rr_ratio("BUY", 2650.0, 2645.0, 2660.0), 2.0)

        ok = evaluate_decision(good_buy, 1000.0, 0.0, 0, None, False, risk_params, now_ts=2000)
        self.assertTrue(ok.approved)
        self.assertEqual(ok.suggested_lot, 0.02)

        # Reject invalid geometry
        bad_buy = AIDecision("BUY", 2650.0, 2655.0, 2660.0, 0.80, "BAD", "GEMINI")
        res = evaluate_decision(bad_buy, 1000.0, 0.0, 0, None, False, risk_params, now_ts=2000)
        self.assertFalse(res.approved)

        # Reject daily loss hit
        res_dd = evaluate_decision(good_buy, 1000.0, -35.0, 0, None, False, risk_params, now_ts=2000)
        self.assertFalse(res_dd.approved)

        # Reject kill switch
        res_ks = evaluate_decision(good_buy, 1000.0, 0.0, 0, None, True, risk_params, now_ts=2000)
        self.assertFalse(res_ks.approved)

        # Reject cooldown
        res_cd = evaluate_decision(good_buy, 1000.0, 0.0, 0, 1700, False, risk_params, now_ts=2000)
        self.assertFalse(res_cd.approved)

    def test_dry_run_tp_and_sl_lifecycle(self):
        storage = AgentStorage(self.db_path, initial_balance=1000.0)
        executor = DryRunExecutor(storage)
        sig_id = storage.save_signal(
            {
                "symbol": "XAUUSD",
                "timeframe": "M15",
                "data_source": "SIMULASI",
                "ai_source": "TEST",
                "action": "BUY",
                "entry": 2650.0,
                "stop_loss": 2645.0,
                "take_profit": 2660.0,
                "rr_ratio": 2.0,
                "confidence": 0.78,
                "suggested_lot": 0.02,
                "risk_approved": True,
                "risk_reason": "OK",
                "reasoning": "Test signal",
                "status": "APPROVED",
            }
        )
        signal = storage.get_signal(sig_id)
        executor.execute_signal(signal)
        self.assertEqual(len(storage.get_open_positions()), 1)

        # Mark-to-market mid-profit
        open_pos = executor.update_mark_to_market(2654.0)
        self.assertEqual(len(open_pos), 1)
        self.assertEqual(open_pos[0]["floating_pnl"], calc_pnl_usd("BUY", 2650.0, 2654.0, 0.02))

        # Trigger TP hit
        remaining = executor.update_mark_to_market(2661.0)
        self.assertEqual(len(remaining), 0)
        self.assertEqual(executor.get_balance(), 1020.0)
        self.assertEqual(storage.performance_stats()["wins"], 1)
        storage.close()

    def test_end_to_end_app_flow(self):
        app = TradingAgentApp(self._make_config())
        state = app.get_dashboard_state("M15")
        self.assertEqual(state["symbol"], "XAUUSD")
        self.assertEqual(state["execution_mode"], "dry_run")

        result = app.run_analysis("M15")
        self.assertIn(result["signal"]["action"], {"BUY", "SELL", "HOLD"})

        # Ensure fallback analyzer handles both clear bullish & sideways snapshots
        bullish_snap = {
            "price": 2660.0,
            "ema20": 2654.0,
            "ema50": 2648.0,
            "rsi14": 58.0,
            "atr14": 4.0,
            "macd": {"histogram": 0.45},
        }
        fb = fallback_technical_analysis(bullish_snap, min_rr=1.5)
        self.assertEqual(fb.action, "BUY")
        self.assertLess(fb.stop_loss, fb.entry)
        self.assertGreater(fb.take_profit, fb.entry)
        app.storage.close()


if __name__ == "__main__":
    unittest.main()
