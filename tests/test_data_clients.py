"""Tests for stock-service REST client and Redis rules client (mocked I/O)."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
import requests

from reporting_service.config import ReportingSettings
from reporting_service.data.rules_client import (
    RulesClient,
    RULES_CONFIG_KEY,
    SYMBOL_RULES_PREFIX,
    EXIT_STRATEGY_KEY,
    RULES_UPDATED_KEY,
)
from reporting_service.data.stock_service_client import (
    FeedbackEntry,
    StockServiceClient,
)


# ===========================================================================
# StockServiceClient
# ===========================================================================

class TestFeedbackEntry:
    def test_from_dict_full(self):
        e = FeedbackEntry.from_dict({
            "symbol": "AAPL",
            "signal": "BUY",
            "action": "traded",
            "confidence": 0.8,
            "feedback_timestamp": "2026-01-01T10:00:00Z",
        })
        assert e.symbol == "AAPL"
        assert e.action == "traded"
        assert e.confidence == 0.8
        assert e.feedback_timestamp.year == 2026

    def test_from_dict_defaults(self):
        e = FeedbackEntry.from_dict({})
        assert e.symbol == ""
        assert e.feedback_timestamp is None

    def test_from_dict_bad_timestamp(self):
        e = FeedbackEntry.from_dict({"symbol": "X", "feedback_timestamp": "not-a-date"})
        assert e.feedback_timestamp is None


class TestStockServiceClient:
    def test_base_url_strip_trailing_slash(self):
        c = StockServiceClient(base_url="http://svc:8081/")
        assert c._base_url == "http://svc:8081"

    def test_headers_with_api_key(self):
        c = StockServiceClient(api_key="secret")
        assert c._headers == {"X-API-Key": "secret"}

    def test_headers_without_api_key(self):
        c = StockServiceClient()
        assert c._headers == {}

    def test_get_feedback_success(self):
        c = StockServiceClient()
        resp = MagicMock()
        resp.json.return_value = [
            {"symbol": "AAPL", "signal": "BUY", "action": "traded"},
            {"symbol": "MSFT", "signal": "SELL", "action": "skipped"},
        ]
        with patch("reporting_service.data.stock_service_client.requests.get",
                   return_value=resp) as g:
            entries = c.get_feedback(since_days=30, symbol="AAPL")
        assert len(entries) == 2
        assert entries[0].symbol == "AAPL"
        # symbol param forwarded
        assert g.call_args.kwargs["params"]["symbol"] == "AAPL"

    def test_get_feedback_null_response(self):
        c = StockServiceClient()
        resp = MagicMock()
        resp.json.return_value = None
        with patch("reporting_service.data.stock_service_client.requests.get",
                   return_value=resp):
            assert c.get_feedback() == []

    def test_get_feedback_request_exception(self):
        c = StockServiceClient()
        with patch("reporting_service.data.stock_service_client.requests.get",
                   side_effect=requests.RequestException("boom")):
            assert c.get_feedback() == []

    def test_get_feedback_summary_success(self):
        c = StockServiceClient()
        resp = MagicMock()
        resp.json.return_value = {"total": 5, "traded": 3, "skipped": 2}
        with patch("reporting_service.data.stock_service_client.requests.get",
                   return_value=resp):
            assert c.get_feedback_summary() == {"total": 5, "traded": 3, "skipped": 2}

    def test_get_feedback_summary_error_returns_default(self):
        c = StockServiceClient()
        with patch("reporting_service.data.stock_service_client.requests.get",
                   side_effect=requests.RequestException("boom")):
            assert c.get_feedback_summary() == {"total": 0, "traded": 0, "skipped": 0}


# ===========================================================================
# RulesClient
# ===========================================================================

@pytest.fixture
def rules_client():
    return RulesClient(ReportingSettings())


def _connected(rc):
    rc._redis = MagicMock()
    return rc._redis


class TestRulesClientConnect:
    def test_connect_success(self, rules_client):
        with patch("reporting_service.data.rules_client.redis.Redis") as R:
            R.return_value.ping.return_value = True
            assert rules_client.connect() is True

    def test_connect_failure(self, rules_client):
        import redis as _redis
        with patch("reporting_service.data.rules_client.redis.Redis",
                   side_effect=_redis.RedisError("down")):
            assert rules_client.connect() is False

    def test_close(self, rules_client):
        mock = _connected(rules_client)
        rules_client.close()
        mock.close.assert_called_once()
        assert rules_client._redis is None


class TestRulesClientGetConfig:
    def test_returns_cache_when_not_connected(self, rules_client):
        rules_client._config_cache = {"rules": {}}
        assert rules_client.get_config() == {"rules": {}}

    def test_loads_from_redis(self, rules_client):
        mock = _connected(rules_client)
        mock.get.return_value = '{"rules": {"trend": {"enabled": true}}}'
        cfg = rules_client.get_config(force_refresh=True)
        assert cfg["rules"]["trend"]["enabled"] is True
        mock.get.assert_called_with(RULES_CONFIG_KEY)

    def test_uses_cache_within_ttl(self, rules_client):
        mock = _connected(rules_client)
        mock.get.return_value = '{"rules": {}}'
        rules_client.get_config(force_refresh=True)
        mock.get.reset_mock()
        # Second call within TTL should not hit Redis
        rules_client.get_config()
        mock.get.assert_not_called()

    def test_handles_redis_error(self, rules_client):
        import redis as _redis
        mock = _connected(rules_client)
        mock.get.side_effect = _redis.RedisError("err")
        assert rules_client.get_config(force_refresh=True) is None


class TestRulesClientExitStrategy:
    def test_default_when_not_connected(self, rules_client):
        assert rules_client.get_exit_strategy("AAPL") == {
            "profit_target": 0.07, "stop_loss": 0.05
        }

    def test_symbol_specific_override(self, rules_client):
        mock = _connected(rules_client)
        mock.get.return_value = '{"exit_strategy": {"profit_target": 0.1, "stop_loss": 0.04}}'
        es = rules_client.get_exit_strategy("AAPL")
        assert es == {"profit_target": 0.1, "stop_loss": 0.04}

    def test_falls_back_to_default_key(self, rules_client):
        mock = _connected(rules_client)
        # symbol key returns None, default key returns a value
        mock.get.side_effect = [None, '{"profit_target": 0.08, "stop_loss": 0.06}']
        es = rules_client.get_exit_strategy("AAPL")
        assert es == {"profit_target": 0.08, "stop_loss": 0.06}

    def test_returns_default_on_error(self, rules_client):
        import redis as _redis
        mock = _connected(rules_client)
        mock.get.side_effect = _redis.RedisError("err")
        assert rules_client.get_exit_strategy("AAPL")["stop_loss"] == 0.05

    def test_get_stop_loss_pct(self, rules_client):
        with patch.object(rules_client, "get_exit_strategy",
                          return_value={"stop_loss": 0.09}):
            assert rules_client.get_stop_loss_pct("AAPL") == 0.09

    def test_get_profit_target_pct(self, rules_client):
        with patch.object(rules_client, "get_exit_strategy",
                          return_value={"profit_target": 0.12}):
            assert rules_client.get_profit_target_pct("AAPL") == 0.12


class TestRulesClientMisc:
    def test_get_enabled_rules(self, rules_client):
        with patch.object(rules_client, "get_config", return_value={
            "rules": {"a": {"enabled": True}, "b": {"enabled": False}}
        }):
            assert rules_client.get_enabled_rules() == ["a"]

    def test_get_enabled_rules_empty(self, rules_client):
        with patch.object(rules_client, "get_config", return_value=None):
            assert rules_client.get_enabled_rules() == []

    def test_get_rule_settings(self, rules_client):
        with patch.object(rules_client, "get_config", return_value={
            "rules": {"trend": {"enabled": True, "weight": 1.0}}
        }):
            assert rules_client.get_rule_settings("trend")["weight"] == 1.0

    def test_get_rule_settings_no_config(self, rules_client):
        with patch.object(rules_client, "get_config", return_value=None):
            assert rules_client.get_rule_settings("trend") is None

    def test_get_symbol_config(self, rules_client):
        mock = _connected(rules_client)
        mock.get.return_value = '{"foo": "bar"}'
        assert rules_client.get_symbol_config("AAPL") == {"foo": "bar"}
        mock.get.assert_called_with(f"{SYMBOL_RULES_PREFIX}AAPL")

    def test_get_symbol_config_not_connected(self, rules_client):
        assert rules_client.get_symbol_config("AAPL") is None

    def test_get_symbol_config_error(self, rules_client):
        import redis as _redis
        mock = _connected(rules_client)
        mock.get.side_effect = _redis.RedisError("err")
        assert rules_client.get_symbol_config("AAPL") is None

    def test_get_last_updated(self, rules_client):
        mock = _connected(rules_client)
        mock.get.return_value = "2026-01-01T00:00:00"
        assert rules_client.get_last_updated() == datetime(2026, 1, 1)
        mock.get.assert_called_with(RULES_UPDATED_KEY)

    def test_get_last_updated_not_connected(self, rules_client):
        assert rules_client.get_last_updated() is None

    def test_get_last_updated_bad_value(self, rules_client):
        mock = _connected(rules_client)
        mock.get.return_value = "not-a-date"
        assert rules_client.get_last_updated() is None
