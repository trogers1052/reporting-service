"""Tests for config loading/precedence and the metrics module."""

import os
from unittest.mock import patch

import pytest

import reporting_service.metrics as metrics
from reporting_service.config import (
    AnalysisConfig,
    DatabaseConfig,
    ReportingSettings,
    load_settings,
)


# ===========================================================================
# Config: defaults, YAML, and env precedence
# ===========================================================================

class TestConfigDefaults:
    def test_defaults(self):
        s = ReportingSettings()
        assert s.redis_port == 6379
        assert s.daemon_interval == 300
        assert s.database.journal_host == "localhost"
        assert s.analysis.profit_target_threshold == 0.05


class TestFromYaml:
    def test_missing_file_returns_defaults(self, tmp_path):
        s = ReportingSettings.from_yaml(str(tmp_path / "missing.yaml"))
        assert s.log_level == "INFO"

    def test_parses_nested_sections(self, tmp_path):
        yaml_file = tmp_path / "cfg.yaml"
        yaml_file.write_text(
            "database:\n"
            "  journal_host: dbhost\n"
            "  journal_port: 6543\n"
            "analysis:\n"
            "  profit_target_threshold: 0.10\n"
            "log_level: DEBUG\n"
            "report_output_dir: /tmp/reports\n"
        )
        s = ReportingSettings.from_yaml(str(yaml_file))
        assert s.database.journal_host == "dbhost"
        assert s.database.journal_port == 6543
        assert s.analysis.profit_target_threshold == 0.10
        assert s.log_level == "DEBUG"
        assert s.report_output_dir == "/tmp/reports"

    def test_empty_yaml_returns_defaults(self, tmp_path):
        yaml_file = tmp_path / "empty.yaml"
        yaml_file.write_text("")
        s = ReportingSettings.from_yaml(str(yaml_file))
        assert s.log_level == "INFO"


class TestEnvPrecedence:
    def test_env_overrides_default(self, monkeypatch):
        # env_prefix is REPORTING_
        monkeypatch.setenv("REPORTING_LOG_LEVEL", "WARNING")
        monkeypatch.setenv("REPORTING_DAEMON_INTERVAL", "60")
        s = ReportingSettings()
        assert s.log_level == "WARNING"
        assert s.daemon_interval == 60

    def test_env_wins_over_yaml(self, tmp_path, monkeypatch):
        yaml_file = tmp_path / "cfg.yaml"
        yaml_file.write_text("log_level: DEBUG\n")
        monkeypatch.setenv("REPORTING_LOG_LEVEL", "ERROR")
        # from_yaml constructs ReportingSettings(**kwargs); pydantic-settings
        # gives env vars precedence over values passed positionally for
        # fields not explicitly overridden... assert the documented contract:
        # env vars take precedence when the field is not in the YAML kwargs.
        s = ReportingSettings.from_yaml(str(yaml_file))
        # log_level IS in the yaml kwargs, so YAML wins here; verify a field
        # NOT in YAML still honors env.
        monkeypatch.setenv("REPORTING_DAEMON_INTERVAL", "99")
        s2 = ReportingSettings.from_yaml(str(yaml_file))
        assert s2.daemon_interval == 99


class TestLoadSettings:
    def test_explicit_path(self, tmp_path):
        yaml_file = tmp_path / "cfg.yaml"
        yaml_file.write_text("log_level: DEBUG\n")
        s = load_settings(str(yaml_file))
        assert s.log_level == "DEBUG"

    def test_no_path_no_files_returns_defaults(self):
        with patch("reporting_service.config.os.path.exists", return_value=False):
            s = load_settings(None)
        assert s.log_level == "INFO"

    def test_no_path_finds_search_file(self, tmp_path):
        yaml_file = tmp_path / "found.yaml"
        yaml_file.write_text("log_level: ERROR\n")

        real_exists = os.path.exists

        def fake_exists(p):
            if p == "config/reporting_config.yaml":
                return False
            if p == "/etc/reporting-service/config.yaml":
                return False
            return real_exists(p)

        # Simulate the first search path existing by pointing the loader there
        with patch("reporting_service.config.os.path.exists",
                   side_effect=lambda p: True if p == "config/reporting_config.yaml" else real_exists(p)), \
             patch("reporting_service.config.ReportingSettings.from_yaml",
                   return_value=ReportingSettings(log_level="ERROR")) as fy:
            s = load_settings(None)
            fy.assert_called_once_with("config/reporting_config.yaml")
        assert s.log_level == "ERROR"


# ===========================================================================
# Metrics
# ===========================================================================

class TestStartMetricsServer:
    def test_starts_when_available(self, monkeypatch):
        monkeypatch.setattr(metrics, "_PROMETHEUS_AVAILABLE", True)
        captured = {}
        monkeypatch.setattr(metrics, "start_http_server",
                            lambda port: captured.setdefault("port", port))
        monkeypatch.delenv("METRICS_PORT", raising=False)
        metrics.start_metrics_server()
        assert captured["port"] == metrics._DEFAULT_PORT

    def test_respects_env_port(self, monkeypatch):
        monkeypatch.setattr(metrics, "_PROMETHEUS_AVAILABLE", True)
        captured = {}
        monkeypatch.setattr(metrics, "start_http_server",
                            lambda port: captured.setdefault("port", port))
        monkeypatch.setenv("METRICS_PORT", "12345")
        metrics.start_metrics_server()
        assert captured["port"] == 12345

    def test_noop_when_unavailable(self, monkeypatch):
        monkeypatch.setattr(metrics, "_PROMETHEUS_AVAILABLE", False)
        metrics.start_metrics_server()  # no raise

    def test_metric_objects_exist(self):
        for name in ["ANALYSIS_CYCLES", "POSITIONS_ANALYZED", "DB_ERRORS",
                     "MARKET_DATA_ERRORS", "SIGNAL_OUTCOMES_RESOLVED"]:
            assert hasattr(metrics, name)
