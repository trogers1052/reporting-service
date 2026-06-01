"""Tests for ReportingRunner and the CLI main() with mocked components."""

import json
import sys
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

import reporting_service.runner as runner_mod
from reporting_service.runner import ReportingRunner, _start_health_server, main


@pytest.fixture
def runner():
    # Build a runner with a stubbed settings load and a mocked TradeAnalyzer.
    from reporting_service.config import ReportingSettings
    with patch("reporting_service.runner.load_settings", return_value=ReportingSettings()), \
         patch("reporting_service.runner.TradeAnalyzer") as TA:
        r = ReportingRunner()
        r.analyzer = TA.return_value
    return r


def _analysis(compliance=0.9, matched=True):
    a = MagicMock()
    a.rule_compliance_score = compliance
    a.entry_signal_matched = matched
    return a


# ---------------------------------------------------------------------------
# _start_health_server
# ---------------------------------------------------------------------------

class TestHealthServer:
    def test_starts_thread(self):
        with patch("reporting_service.runner.http.server.HTTPServer") as S, \
             patch("reporting_service.runner.threading") as T:
            _start_health_server()
            S.assert_called_once()
            T.Thread.return_value.start.assert_called_once()


# ---------------------------------------------------------------------------
# initialize
# ---------------------------------------------------------------------------

class TestInitialize:
    def test_analyzer_init_fails(self, runner):
        runner.analyzer.initialize.return_value = False
        assert runner.initialize() is False

    def test_success_with_price_tracker(self, runner):
        runner.analyzer.initialize.return_value = True
        with patch("reporting_service.runner.ReportGenerator"), \
             patch("reporting_service.runner.SignalPriceTracker") as SPT:
            SPT.return_value.connect.return_value = True
            assert runner.initialize() is True
            assert runner.price_tracker is not None

    def test_price_tracker_connect_fails(self, runner):
        runner.analyzer.initialize.return_value = True
        with patch("reporting_service.runner.ReportGenerator"), \
             patch("reporting_service.runner.SignalPriceTracker") as SPT:
            SPT.return_value.connect.return_value = False
            assert runner.initialize() is True
            assert runner.price_tracker is None


# ---------------------------------------------------------------------------
# run_analysis / _run_once
# ---------------------------------------------------------------------------

class TestRunAnalysis:
    def test_delegates_to_daemon(self, runner):
        with patch.object(runner, "_run_daemon", return_value=5) as d:
            assert runner.run_analysis(daemon=True, interval_seconds=10) == 5
            d.assert_called_once()

    def test_run_once_unanalyzed(self, runner):
        runner.analyzer.analyze_unanalyzed.return_value = [_analysis(), _analysis(matched=False)]
        assert runner.run_analysis(limit=10) == 2

    def test_run_once_reanalyze_all_with_since(self, runner):
        runner.analyzer.analyze_all.return_value = [_analysis()]
        assert runner.run_analysis(reanalyze_all=True, since_days=7) == 1
        runner.analyzer.analyze_all.assert_called_once()

    def test_run_once_no_analyses(self, runner):
        runner.analyzer.analyze_unanalyzed.return_value = []
        assert runner.run_analysis() == 0


# ---------------------------------------------------------------------------
# _run_daemon
# ---------------------------------------------------------------------------

class TestRunDaemon:
    def test_single_cycle_then_stop(self, runner):
        runner.price_tracker = MagicMock()
        runner.price_tracker.run.return_value = 3
        runner.analyzer.journal_repo._ensure_connected.return_value = True

        def _run_once(**kw):
            runner._running = False  # stop after one cycle
            return 2

        with patch.object(runner, "_run_once", side_effect=_run_once), \
             patch("reporting_service.runner.signal"), \
             patch("reporting_service.runner.time.sleep"):
            total = runner._run_daemon(interval_seconds=1)
            assert total == 2

    def test_reconnect_failure_sleeps_and_continues(self, runner):
        runner.analyzer.journal_repo._ensure_connected.side_effect = [False, True]

        def _run_once(**kw):
            runner._running = False
            return 0

        with patch.object(runner, "_run_once", side_effect=_run_once), \
             patch("reporting_service.runner.signal"), \
             patch("reporting_service.runner.time.sleep"):
            runner._run_daemon(interval_seconds=1)

    def test_price_tracker_error_isolated(self, runner):
        runner.price_tracker = MagicMock()
        runner.price_tracker.run.side_effect = Exception("boom")
        runner.analyzer.journal_repo._ensure_connected.return_value = True

        def _run_once(**kw):
            runner._running = False
            return 1

        with patch.object(runner, "_run_once", side_effect=_run_once), \
             patch("reporting_service.runner.signal"), \
             patch("reporting_service.runner.time.sleep"):
            runner._run_daemon(interval_seconds=1)

    def test_loop_exception_handled(self, runner):
        runner.analyzer.journal_repo._ensure_connected.side_effect = Exception("boom")
        # After first exception, stop running via sleep side effect
        state = {"n": 0}

        def _sleep(_):
            state["n"] += 1
            if state["n"] >= 1:
                runner._running = False

        with patch("reporting_service.runner.signal"), \
             patch("reporting_service.runner.time.sleep", side_effect=_sleep):
            runner._run_daemon(interval_seconds=1)


# ---------------------------------------------------------------------------
# generate_report
# ---------------------------------------------------------------------------

class TestGenerateReport:
    def _report(self):
        report = MagicMock()
        report.to_dict.return_value = {"summary": "ok"}
        return report

    def test_json_default_path(self, runner, tmp_path):
        runner.settings.report_output_dir = str(tmp_path)
        runner.analyzer.generate_report.return_value = self._report()
        path = runner.generate_report(format="json")
        assert path.endswith(".json")
        with open(path) as f:
            assert json.load(f) == {"summary": "ok"}

    def test_markdown(self, runner, tmp_path):
        out = tmp_path / "r.md"
        runner.report_generator = MagicMock()
        runner.report_generator.to_markdown.return_value = "# Report"
        runner.analyzer.generate_report.return_value = self._report()
        path = runner.generate_report(output_path=str(out), format="markdown",
                                      since_days=30)
        assert out.read_text() == "# Report"

    def test_unsupported_format(self, runner, tmp_path):
        runner.analyzer.generate_report.return_value = self._report()
        with pytest.raises(ValueError, match="Unsupported format"):
            runner.generate_report(output_path=str(tmp_path / "x.pdf"), format="pdf")


# ---------------------------------------------------------------------------
# generate_signal_report
# ---------------------------------------------------------------------------

class TestGenerateSignalReport:
    def _report(self, with_signal=True):
        report = MagicMock()
        if with_signal:
            report.signal_outcome.to_dict.return_value = {"win_rate": 0.6}
        else:
            report.signal_outcome = None
        return report

    def test_json_with_signal(self, runner, tmp_path):
        runner.settings.report_output_dir = str(tmp_path)
        runner.analyzer.generate_report.return_value = self._report()
        path = runner.generate_signal_report(format="json")
        with open(path) as f:
            assert json.load(f) == {"win_rate": 0.6}

    def test_json_without_signal(self, runner, tmp_path):
        out = tmp_path / "s.json"
        runner.analyzer.generate_report.return_value = self._report(with_signal=False)
        path = runner.generate_signal_report(output_path=str(out), format="json")
        with open(path) as f:
            assert json.load(f) == {}

    def test_markdown(self, runner, tmp_path):
        out = tmp_path / "s.md"
        runner.report_generator = MagicMock()
        runner.report_generator.to_markdown.return_value = "# Signal"
        runner.analyzer.generate_report.return_value = self._report()
        runner.generate_signal_report(output_path=str(out), format="markdown",
                                      since_days=10)
        assert out.read_text() == "# Signal"

    def test_unsupported_format(self, runner, tmp_path):
        runner.analyzer.generate_report.return_value = self._report()
        with pytest.raises(ValueError):
            runner.generate_signal_report(output_path=str(tmp_path / "x.pdf"),
                                          format="pdf")


# ---------------------------------------------------------------------------
# show_stats / shutdown
# ---------------------------------------------------------------------------

class TestShowStats:
    def test_full_stats(self, runner, capsys):
        runner.analyzer.get_stats.return_value = {
            "total_closed": 10, "total_analyzed": 8,
            "avg_compliance": 0.85, "avg_confidence": 0.7,
            "exit_types": {"profit_target": 5},
            "compliance_by_outcome": {"win": {"avg_compliance": 0.9, "count": 6}},
        }
        runner.show_stats()
        out = capsys.readouterr().out
        assert "Total closed positions: 10" in out
        assert "profit_target: 5" in out

    def test_minimal_stats(self, runner, capsys):
        runner.analyzer.get_stats.return_value = {}
        runner.show_stats()
        assert "Total closed positions: 0" in capsys.readouterr().out


class TestShutdown:
    def test_idempotent(self, runner):
        runner.price_tracker = MagicMock()
        runner.shutdown()
        runner.shutdown()  # second call is a no-op
        runner.analyzer.shutdown.assert_called_once()
        runner.price_tracker.close.assert_called_once()

    def test_without_price_tracker(self, runner):
        runner.price_tracker = None
        runner.shutdown()
        runner.analyzer.shutdown.assert_called_once()


# ---------------------------------------------------------------------------
# main()
# ---------------------------------------------------------------------------

def _run_main(argv):
    runner = MagicMock()
    runner.initialize.return_value = True
    with patch.object(sys, "argv", argv), \
         patch("reporting_service.runner._start_health_server"), \
         patch("reporting_service.runner.start_metrics_server"), \
         patch("reporting_service.runner.ReportingRunner", return_value=runner), \
         patch("reporting_service.runner.signal"), \
         patch("reporting_service.runner.logging"):
        main()
    return runner


class TestMain:
    def test_no_command_exits(self):
        with patch.object(sys, "argv", ["prog"]), \
             patch("reporting_service.runner._start_health_server"), \
             patch("reporting_service.runner.start_metrics_server"), \
             patch("reporting_service.runner.logging"):
            with pytest.raises(SystemExit):
                main()

    def test_init_failure_exits(self):
        runner = MagicMock()
        runner.initialize.return_value = False
        with patch.object(sys, "argv", ["prog", "stats"]), \
             patch("reporting_service.runner._start_health_server"), \
             patch("reporting_service.runner.start_metrics_server"), \
             patch("reporting_service.runner.ReportingRunner", return_value=runner), \
             patch("reporting_service.runner.logging"):
            with pytest.raises(SystemExit):
                main()

    def test_analyze_command(self):
        runner = _run_main(["prog", "analyze", "--limit", "5"])
        runner.run_analysis.assert_called_once()
        runner.shutdown.assert_called_once()

    def test_report_command(self):
        runner = _run_main(["prog", "report", "--format", "json"])
        runner.generate_report.assert_called_once()

    def test_signal_report_command(self):
        runner = _run_main(["prog", "signal-report"])
        runner.generate_signal_report.assert_called_once()

    def test_stats_command(self):
        runner = _run_main(["prog", "stats"])
        runner.show_stats.assert_called_once()

    def test_track_outcomes_with_tracker(self):
        runner = MagicMock()
        runner.initialize.return_value = True
        runner.price_tracker.run.return_value = 4
        with patch.object(sys, "argv", ["prog", "track-outcomes"]), \
             patch("reporting_service.runner._start_health_server"), \
             patch("reporting_service.runner.start_metrics_server"), \
             patch("reporting_service.runner.ReportingRunner", return_value=runner), \
             patch("reporting_service.runner.signal"), \
             patch("reporting_service.runner.logging"):
            main()
        runner.price_tracker.run.assert_called_once()

    def test_track_outcomes_without_tracker(self, capsys):
        runner = MagicMock()
        runner.initialize.return_value = True
        runner.price_tracker = None
        with patch.object(sys, "argv", ["prog", "track-outcomes"]), \
             patch("reporting_service.runner._start_health_server"), \
             patch("reporting_service.runner.start_metrics_server"), \
             patch("reporting_service.runner.ReportingRunner", return_value=runner), \
             patch("reporting_service.runner.signal"), \
             patch("reporting_service.runner.logging"):
            main()
        assert "not available" in capsys.readouterr().out
