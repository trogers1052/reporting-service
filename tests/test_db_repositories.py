"""Tests for JournalRepository and MarketDataLoader with mocked psycopg2."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import psycopg2
import pytest

from reporting_service.config import ReportingSettings
from reporting_service.data.journal_repository import JournalRepository
from reporting_service.data.market_data import MarketDataLoader


def _cursor_cm(cursor):
    """Wrap a cursor mock so it works as a context manager."""
    cm = MagicMock()
    cm.__enter__.return_value = cursor
    cm.__exit__.return_value = False
    return cm


def _conn_with_cursor(cursor):
    conn = MagicMock()
    conn.cursor.return_value = _cursor_cm(cursor)
    return conn


def _position_row(**over):
    row = {
        "id": 1, "symbol": "AAPL", "entry_order_id": "o1", "exit_order_id": "o2",
        "entry_price": 100.0, "exit_price": 110.0, "quantity": 10,
        "entry_date": datetime(2026, 1, 1), "exit_date": datetime(2026, 1, 5),
        "realized_pl": 100.0, "realized_pl_pct": 10.0, "holding_days": 4,
        "status": "closed", "rule_compliance_score": 0.9,
        "entry_signal_confidence": 0.7, "entry_signal_type": "BUY",
        "position_size_deviation": 0.1, "exit_type": "profit_target",
        "risk_metrics_at_entry": None, "analyzed_at": None, "created_at": None,
    }
    row.update(over)
    return row


# ===========================================================================
# JournalRepository
# ===========================================================================

@pytest.fixture
def repo():
    return JournalRepository(ReportingSettings())


class TestJournalConnect:
    def test_connect_success(self, repo):
        with patch("reporting_service.data.journal_repository.psycopg2.connect",
                   return_value=MagicMock()):
            assert repo.connect() is True

    def test_connect_failure(self, repo):
        with patch("reporting_service.data.journal_repository.psycopg2.connect",
                   side_effect=psycopg2.Error("down")):
            assert repo.connect() is False

    def test_close(self, repo):
        repo._conn = MagicMock()
        repo.close()
        assert repo._conn is None

    def test_close_swallows_error(self, repo):
        repo._conn = MagicMock()
        repo._conn.close.side_effect = Exception("x")
        repo.close()
        assert repo._conn is None


class TestEnsureConnected:
    def test_connects_when_none(self, repo):
        with patch.object(repo, "connect", return_value=True) as c:
            assert repo._ensure_connected() is True
            c.assert_called_once()

    def test_healthy_connection(self, repo):
        cursor = MagicMock()
        repo._conn = _conn_with_cursor(cursor)
        assert repo._ensure_connected() is True

    def test_reconnects_on_error(self, repo):
        repo._conn = MagicMock()
        repo._conn.cursor.side_effect = psycopg2.Error("lost")
        with patch.object(repo, "connect", return_value=True) as c:
            assert repo._ensure_connected() is True
            c.assert_called_once()


class TestEnsureAnalysisColumns:
    def test_noop_without_conn(self, repo):
        repo.ensure_analysis_columns()  # no raise

    def test_adds_columns(self, repo):
        cursor = MagicMock()
        repo._conn = _conn_with_cursor(cursor)
        repo.ensure_analysis_columns()
        assert cursor.execute.call_count == 8
        repo._conn.commit.assert_called_once()

    def test_rolls_back_on_error(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("boom")
        repo._conn = _conn_with_cursor(cursor)
        repo.ensure_analysis_columns()
        repo._conn.rollback.assert_called_once()


class TestGetClosedPositions:
    def test_empty_when_not_connected(self, repo):
        assert repo.get_closed_positions() == []

    def test_returns_positions(self, repo):
        cursor = MagicMock()
        cursor.fetchall.return_value = [_position_row(), _position_row(id=2)]
        repo._conn = _conn_with_cursor(cursor)
        positions = repo.get_closed_positions(limit=5, unanalyzed_only=True,
                                               since=datetime(2026, 1, 1))
        assert len(positions) == 2
        assert positions[0].symbol == "AAPL"

    def test_limit_capped_at_max(self, repo):
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        repo._conn = _conn_with_cursor(cursor)
        repo.get_closed_positions(limit=999999)
        params = cursor.execute.call_args[0][1]
        assert params[-1] == JournalRepository.MAX_QUERY_LIMIT

    def test_operational_error_reraises(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.OperationalError("conn")
        repo._conn = _conn_with_cursor(cursor)
        with pytest.raises(psycopg2.OperationalError):
            repo.get_closed_positions()

    def test_other_error_returns_empty(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_closed_positions() == []


class TestGetPositionById:
    def test_none_when_not_connected(self, repo):
        assert repo.get_position_by_id(1) is None

    def test_returns_position(self, repo):
        cursor = MagicMock()
        cursor.fetchone.return_value = _position_row()
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_position_by_id(1).symbol == "AAPL"

    def test_none_when_missing(self, repo):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_position_by_id(99) is None

    def test_error_returns_none(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_position_by_id(1) is None


class TestGetPositionsByIds:
    def test_empty_ids(self, repo):
        repo._conn = MagicMock()
        assert repo.get_positions_by_ids([]) == []

    def test_not_connected(self, repo):
        assert repo.get_positions_by_ids([1, 2]) == []

    def test_returns_positions(self, repo):
        cursor = MagicMock()
        cursor.fetchall.return_value = [_position_row()]
        repo._conn = _conn_with_cursor(cursor)
        assert len(repo.get_positions_by_ids([1])) == 1

    def test_error_returns_empty(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_positions_by_ids([1]) == []


class TestTradeQueries:
    def _trade_row(self):
        return {
            "id": 1, "order_id": "o1", "symbol": "AAPL", "side": "buy",
            "quantity": 10, "price": 100.0, "total_amount": 1000.0,
            "fees": 0.0, "executed_at": datetime(2026, 1, 1),
            "position_id": 1, "created_at": None,
        }

    def test_get_trades_not_connected(self, repo):
        assert repo.get_trades_for_position(1) == []

    def test_get_trades_returns(self, repo):
        cursor = MagicMock()
        cursor.fetchall.return_value = [self._trade_row()]
        repo._conn = _conn_with_cursor(cursor)
        assert len(repo.get_trades_for_position(1)) == 1

    def test_get_trades_error(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_trades_for_position(1) == []

    def test_get_entry_trade_not_connected(self, repo):
        assert repo.get_entry_trade("o1") is None

    def test_get_entry_trade_returns(self, repo):
        cursor = MagicMock()
        cursor.fetchone.return_value = self._trade_row()
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_entry_trade("o1").order_id == "o1"

    def test_get_entry_trade_missing(self, repo):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_entry_trade("o1") is None

    def test_get_entry_trade_error(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_entry_trade("o1") is None


class TestGetJournalEntry:
    def _entry_row(self):
        return {
            "id": 1, "position_id": 1, "symbol": "AAPL",
            "entry_reasoning": "trend", "exit_reasoning": "target",
            "what_worked": None, "what_didnt_work": None,
            "lessons_learned": None, "emotional_state": "calm",
            "would_repeat": True, "rating": 5, "tags": None, "notes": None,
            "created_at": None, "updated_at": None,
        }

    def test_not_connected(self, repo):
        assert repo.get_journal_entry(1) is None

    def test_returns_entry(self, repo):
        cursor = MagicMock()
        cursor.fetchone.return_value = self._entry_row()
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_journal_entry(1).symbol == "AAPL"

    def test_missing(self, repo):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_journal_entry(1) is None

    def test_error(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_journal_entry(1) is None


class TestUpdatePositionAnalysis:
    def test_not_connected(self, repo):
        assert repo.update_position_analysis(1, 0.9, 0.7, "BUY", 0.1, "profit_target") is False

    def test_success(self, repo):
        cursor = MagicMock()
        repo._conn = _conn_with_cursor(cursor)
        ok = repo.update_position_analysis(
            1, 0.9, 0.7, "BUY", 0.1, "profit_target",
            risk_metrics={"atr": 3.0}, analysis_notes="ok",
        )
        assert ok is True
        repo._conn.commit.assert_called_once()

    def test_operational_error_reraises(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.OperationalError("conn")
        repo._conn = _conn_with_cursor(cursor)
        with pytest.raises(psycopg2.OperationalError):
            repo.update_position_analysis(1, 0.9, 0.7, "BUY", 0.1, "x")

    def test_other_error_rolls_back(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        repo._conn = _conn_with_cursor(cursor)
        assert repo.update_position_analysis(1, 0.9, 0.7, "BUY", 0.1, "x") is False
        repo._conn.rollback.assert_called_once()


class TestGetAnalysisStats:
    def test_not_connected(self, repo):
        assert repo.get_analysis_stats() == {}

    def test_returns_stats(self, repo):
        cursor = MagicMock()
        # Three sequential queries: summary, exit types, outcome
        cursor.fetchone.return_value = {
            "total_closed": 10, "total_analyzed": 8,
            "avg_compliance": 0.85, "avg_confidence": 0.7,
            "avg_size_deviation": 0.12,
        }
        cursor.fetchall.side_effect = [
            [{"exit_type": "profit_target", "count": 5},
             {"exit_type": "stop_loss", "count": 3}],
            [{"outcome": "win", "avg_compliance": 0.9, "count": 6},
             {"outcome": "loss", "avg_compliance": None, "count": 4}],
        ]
        repo._conn = _conn_with_cursor(cursor)
        stats = repo.get_analysis_stats()
        assert stats["total_closed"] == 10
        assert stats["exit_types"]["profit_target"] == 5
        assert stats["compliance_by_outcome"]["loss"]["avg_compliance"] == 0.0

    def test_error_returns_empty(self, repo):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        repo._conn = _conn_with_cursor(cursor)
        assert repo.get_analysis_stats() == {}


# ===========================================================================
# MarketDataLoader
# ===========================================================================

@pytest.fixture
def loader():
    return MarketDataLoader(ReportingSettings())


class TestMarketDataConnect:
    def test_connect_success(self, loader):
        with patch("reporting_service.data.market_data.psycopg2.connect",
                   return_value=MagicMock()):
            assert loader.connect() is True

    def test_connect_failure(self, loader):
        with patch("reporting_service.data.market_data.psycopg2.connect",
                   side_effect=psycopg2.Error("x")):
            assert loader.connect() is False

    def test_close(self, loader):
        loader._conn = MagicMock()
        loader.close()
        assert loader._conn is None

    def test_ensure_connected_reconnect(self, loader):
        loader._conn = MagicMock()
        loader._conn.cursor.side_effect = psycopg2.Error("lost")
        with patch.object(loader, "connect", return_value=True):
            assert loader._ensure_connected() is True


class TestGetIndicatorsAtTime:
    def test_none_when_not_connected(self, loader):
        assert loader.get_indicators_at_time("AAPL", datetime(2026, 1, 1)) is None

    def test_uses_indicators_table_first(self, loader):
        loader._conn = MagicMock()
        with patch.object(loader, "_get_from_indicators_table",
                          return_value={"rsi_14": 50.0}) as t, \
             patch.object(loader, "_compute_from_ohlcv") as c:
            result = loader.get_indicators_at_time("AAPL", datetime(2026, 1, 1))
            assert result == {"rsi_14": 50.0}
            c.assert_not_called()

    def test_falls_back_to_ohlcv(self, loader):
        loader._conn = MagicMock()
        with patch.object(loader, "_get_from_indicators_table", return_value=None), \
             patch.object(loader, "_compute_from_ohlcv",
                          return_value={"close": 100.0}) as c:
            result = loader.get_indicators_at_time("AAPL", datetime(2026, 1, 1))
            assert result == {"close": 100.0}
            c.assert_called_once()


class TestGetFromIndicatorsTable:
    def test_returns_indicators(self, loader):
        cursor = MagicMock()
        cursor.fetchone.return_value = {
            "id": 1, "symbol": "AAPL", "time": datetime(2026, 1, 1),
            "created_at": None, "rsi_14": "55.0", "sma_20": "100.0",
            "bad_col": "not-a-number",
        }
        loader._conn = _conn_with_cursor(cursor)
        result = loader._get_from_indicators_table(
            "AAPL", datetime(2026, 1, 1), datetime(2026, 1, 2)
        )
        assert result["rsi_14"] == 55.0
        assert "bad_col" not in result
        assert "symbol" not in result

    def test_no_row(self, loader):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        loader._conn = _conn_with_cursor(cursor)
        assert loader._get_from_indicators_table(
            "AAPL", datetime(2026, 1, 1), datetime(2026, 1, 2)) is None

    def test_db_error(self, loader):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        loader._conn = _conn_with_cursor(cursor)
        assert loader._get_from_indicators_table(
            "AAPL", datetime(2026, 1, 1), datetime(2026, 1, 2)) is None


class TestComputeFromOhlcv:
    def _rows(self, n):
        # Most recent first; create a gently rising series.
        return [
            {"close": 100 + i, "high": 101 + i, "low": 99 + i, "volume": 1000 + i}
            for i in range(n)
        ]

    def test_insufficient_data(self, loader):
        cursor = MagicMock()
        cursor.fetchall.return_value = self._rows(10)
        loader._conn = _conn_with_cursor(cursor)
        assert loader._compute_from_ohlcv("AAPL", datetime(2026, 1, 1)) is None

    def test_full_computation(self, loader):
        cursor = MagicMock()
        cursor.fetchall.return_value = self._rows(250)
        loader._conn = _conn_with_cursor(cursor)
        ind = loader._compute_from_ohlcv("AAPL", datetime(2026, 1, 1))
        assert "close" in ind
        assert "sma_20" in ind
        assert "sma_50" in ind
        assert "sma_200" in ind
        assert "atr_14" in ind
        assert "rsi_14" in ind
        assert "avg_volume_20" in ind

    def test_rsi_all_gains_caps_at_100(self, loader):
        cursor = MagicMock()
        # Rows are most-recent-first; the loader reverses to chronological
        # order. A descending most-recent-first series is monotonically
        # rising chronologically -> no losses -> avg_loss == 0 -> rsi == 100.
        cursor.fetchall.return_value = [
            {"close": 200 - i, "high": 201 - i, "low": 199 - i, "volume": 1000}
            for i in range(30)
        ]
        loader._conn = _conn_with_cursor(cursor)
        ind = loader._compute_from_ohlcv("AAPL", datetime(2026, 1, 1))
        assert ind["rsi_14"] == 100

    def test_db_error(self, loader):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        loader._conn = _conn_with_cursor(cursor)
        assert loader._compute_from_ohlcv("AAPL", datetime(2026, 1, 1)) is None


class TestGetPriceAtTime:
    def test_not_connected(self, loader):
        assert loader.get_price_at_time("AAPL", datetime(2026, 1, 1)) is None

    def test_returns_price(self, loader):
        cursor = MagicMock()
        cursor.fetchone.return_value = [123.45]
        loader._conn = _conn_with_cursor(cursor)
        assert loader.get_price_at_time("AAPL", datetime(2026, 1, 1)) == 123.45

    def test_no_row(self, loader):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        loader._conn = _conn_with_cursor(cursor)
        assert loader.get_price_at_time("AAPL", datetime(2026, 1, 1)) is None

    def test_error(self, loader):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        loader._conn = _conn_with_cursor(cursor)
        assert loader.get_price_at_time("AAPL", datetime(2026, 1, 1)) is None


class TestGetDailyReturns:
    def test_not_connected(self, loader):
        assert loader.get_daily_returns("AAPL") is None

    def test_too_few_rows(self, loader):
        cursor = MagicMock()
        cursor.fetchall.return_value = [{"close": 100.0}]
        loader._conn = _conn_with_cursor(cursor)
        assert loader.get_daily_returns("AAPL") is None

    def test_computes_returns(self, loader):
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            {"close": 100.0}, {"close": 110.0}, {"close": 99.0},
        ]
        loader._conn = _conn_with_cursor(cursor)
        returns = loader.get_daily_returns("AAPL", lookback_days=10)
        assert len(returns) == 2
        assert returns[0] == pytest.approx(0.1)

    def test_truncates_to_lookback(self, loader):
        cursor = MagicMock()
        cursor.fetchall.return_value = [{"close": 100.0 + i} for i in range(20)]
        loader._conn = _conn_with_cursor(cursor)
        returns = loader.get_daily_returns("AAPL", lookback_days=5)
        assert len(returns) == 5

    def test_error(self, loader):
        cursor = MagicMock()
        cursor.execute.side_effect = psycopg2.Error("x")
        loader._conn = _conn_with_cursor(cursor)
        assert loader.get_daily_returns("AAPL") is None
