"""Tests for TradeAnalyzer orchestration with mocked repos/analyzers."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from reporting_service.analyzer import TradeAnalyzer
from reporting_service.config import ReportingSettings
from reporting_service.models.analysis import ExitType


@pytest.fixture
def analyzer():
    a = TradeAnalyzer(ReportingSettings())
    a.journal_repo = MagicMock()
    a.market_data = MagicMock()
    return a


def _mark_initialized(a):
    a._initialized = True
    a.deviation_analyzer = MagicMock()
    return a.deviation_analyzer


# ---------------------------------------------------------------------------
# initialize
# ---------------------------------------------------------------------------

class TestInitialize:
    def test_success(self, analyzer):
        analyzer.journal_repo.connect.return_value = True
        analyzer.market_data.connect.return_value = True
        with patch("reporting_service.analyzer.DeviationAnalyzer") as DA:
            assert analyzer.initialize() is True
            assert analyzer._initialized is True
            DA.return_value.initialize.assert_called_once()

    def test_journal_connect_failure(self, analyzer):
        analyzer.journal_repo.connect.return_value = False
        assert analyzer.initialize() is False

    def test_market_data_failure_continues(self, analyzer):
        analyzer.journal_repo.connect.return_value = True
        analyzer.market_data.connect.return_value = False
        with patch("reporting_service.analyzer.DeviationAnalyzer"):
            assert analyzer.initialize() is True

    def test_exception_returns_false(self, analyzer):
        analyzer.journal_repo.connect.side_effect = Exception("boom")
        assert analyzer.initialize() is False


# ---------------------------------------------------------------------------
# analyze_unanalyzed
# ---------------------------------------------------------------------------

class TestAnalyzeUnanalyzed:
    def test_initializes_when_needed_and_fails(self, analyzer):
        with patch.object(analyzer, "initialize", return_value=False):
            assert analyzer.analyze_unanalyzed() == []

    def test_analyzes_positions(self, analyzer, sample_analysis, sample_position):
        dev = _mark_initialized(analyzer)
        analyzer.journal_repo.get_closed_positions.return_value = [sample_position]
        dev.analyze_position.return_value = sample_analysis
        with patch.object(analyzer, "_update_position") as upd:
            result = analyzer.analyze_unanalyzed(limit=10)
            assert len(result) == 1
            upd.assert_called_once()

    def test_skips_db_update(self, analyzer, sample_analysis, sample_position):
        dev = _mark_initialized(analyzer)
        analyzer.journal_repo.get_closed_positions.return_value = [sample_position]
        dev.analyze_position.return_value = sample_analysis
        with patch.object(analyzer, "_update_position") as upd:
            analyzer.analyze_unanalyzed(update_db=False)
            upd.assert_not_called()

    def test_per_position_error_is_isolated(self, analyzer, sample_position):
        dev = _mark_initialized(analyzer)
        analyzer.journal_repo.get_closed_positions.return_value = [sample_position]
        dev.analyze_position.side_effect = Exception("boom")
        # Should not raise; returns empty list
        assert analyzer.analyze_unanalyzed() == []


# ---------------------------------------------------------------------------
# analyze_position
# ---------------------------------------------------------------------------

class TestAnalyzePosition:
    def test_init_fails(self, analyzer):
        with patch.object(analyzer, "initialize", return_value=False):
            assert analyzer.analyze_position(1) is None

    def test_position_not_found(self, analyzer):
        _mark_initialized(analyzer)
        analyzer.journal_repo.get_position_by_id.return_value = None
        assert analyzer.analyze_position(99) is None

    def test_success(self, analyzer, sample_analysis, sample_position):
        dev = _mark_initialized(analyzer)
        analyzer.journal_repo.get_position_by_id.return_value = sample_position
        dev.analyze_position.return_value = sample_analysis
        with patch.object(analyzer, "_update_position") as upd:
            result = analyzer.analyze_position(1)
            assert result is sample_analysis
            upd.assert_called_once()


# ---------------------------------------------------------------------------
# analyze_all
# ---------------------------------------------------------------------------

class TestAnalyzeAll:
    def test_init_fails(self, analyzer):
        with patch.object(analyzer, "initialize", return_value=False):
            assert analyzer.analyze_all() == []

    def test_analyzes(self, analyzer, sample_analysis, sample_position):
        dev = _mark_initialized(analyzer)
        analyzer.journal_repo.get_closed_positions.return_value = [sample_position, sample_position]
        dev.analyze_position.return_value = sample_analysis
        with patch.object(analyzer, "_update_position"):
            assert len(analyzer.analyze_all(since=datetime(2026, 1, 1))) == 2

    def test_error_isolated(self, analyzer, sample_position):
        dev = _mark_initialized(analyzer)
        analyzer.journal_repo.get_closed_positions.return_value = [sample_position]
        dev.analyze_position.side_effect = Exception("boom")
        assert analyzer.analyze_all() == []


# ---------------------------------------------------------------------------
# generate_report / get_stats / _update_position / shutdown
# ---------------------------------------------------------------------------

class TestMisc:
    def test_generate_report_with_analyses(self, analyzer, sample_analysis):
        dev = _mark_initialized(analyzer)
        dev.generate_report.return_value = "REPORT"
        result = analyzer.generate_report(analyses=[sample_analysis])
        assert result == "REPORT"

    def test_generate_report_analyzes_when_none(self, analyzer):
        dev = _mark_initialized(analyzer)
        dev.generate_report.return_value = "REPORT"
        with patch.object(analyzer, "analyze_all", return_value=[]) as aa:
            analyzer.generate_report()
            aa.assert_called_once()

    def test_update_position_with_notes(self, analyzer, sample_analysis):
        sample_analysis.notes = ["note1"]
        sample_analysis.warnings = ["warn1"]
        analyzer._update_position(1, sample_analysis)
        call = analyzer.journal_repo.update_position_analysis.call_args
        assert call.kwargs["analysis_notes"] == "note1; warn1"
        assert call.kwargs["exit_type"] == sample_analysis.exit_type.value

    def test_update_position_no_notes(self, analyzer, sample_analysis):
        sample_analysis.notes = []
        sample_analysis.warnings = []
        analyzer._update_position(1, sample_analysis)
        call = analyzer.journal_repo.update_position_analysis.call_args
        assert call.kwargs["analysis_notes"] is None

    def test_get_stats(self, analyzer):
        _mark_initialized(analyzer)
        analyzer.journal_repo.get_analysis_stats.return_value = {"total_closed": 5}
        assert analyzer.get_stats() == {"total_closed": 5}

    def test_get_stats_initializes(self, analyzer):
        analyzer.journal_repo.get_analysis_stats.return_value = {}
        with patch.object(analyzer, "initialize") as init:
            analyzer.get_stats()
            init.assert_called_once()

    def test_shutdown(self, analyzer):
        analyzer.deviation_analyzer = MagicMock()
        analyzer.shutdown()
        analyzer.deviation_analyzer.close.assert_called_once()
        analyzer.journal_repo.close.assert_called_once()
        analyzer.market_data.close.assert_called_once()

    def test_shutdown_without_deviation_analyzer(self, analyzer):
        analyzer.deviation_analyzer = None
        analyzer.shutdown()  # no raise
