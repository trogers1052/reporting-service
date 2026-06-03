"""
Reporting service configuration.

``ReportingSettings`` subclasses :class:`trading_commons.config.BaseServiceSettings`,
inheriting the shared Kafka / Redis / Telegram blocks, Docker-secrets support,
the ``redis_url`` helper, and the **env > YAML > defaults** ``from_yaml`` loader
(which fixes the precedence bug where YAML values silently shadowed env vars).
"""

import os
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from trading_commons.config import BaseServiceSettings


class DatabaseConfig(BaseSettings):
    """Database connection configuration."""

    # Journal database (PostgreSQL)
    journal_host: str = "localhost"
    journal_port: int = 5432
    journal_db: str = "trading_journal"
    journal_user: str = "postgres"
    journal_password: str = ""

    # TimescaleDB for market data
    timescale_host: str = "localhost"
    timescale_port: int = 5432
    timescale_db: str = "market_data"
    timescale_user: str = "postgres"
    timescale_password: str = ""


class AnalysisConfig(BaseSettings):
    """Analysis configuration."""

    # Exit type detection thresholds
    profit_target_threshold: float = 0.05  # 5% gain = profit target
    stop_loss_threshold: float = -0.03  # 3% loss = stop loss

    # Position sizing tolerance
    position_size_tolerance: float = 0.20  # 20% deviation is acceptable

    # Lookback for indicator data
    indicator_lookback_minutes: int = 60  # Look back 1 hour for entry indicators

    # Minimum confidence to consider a signal valid
    min_signal_confidence: float = 0.50


class ReportingSettings(BaseServiceSettings):
    """Main reporting service settings."""

    model_config = SettingsConfigDict(
        env_prefix="REPORTING_",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Sensitive fields loadable from Docker secrets (/run/secrets/<name>).
    SECRET_FIELDS = BaseServiceSettings.SECRET_FIELDS + ("redis_password",)

    # Database configs
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)

    # Analysis configs
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)

    # Redis configuration (for rules cache) — overrides BaseServiceSettings
    # defaults to preserve reporting-service's historical values (db 1, and a
    # string password rather than Optional[str]).
    redis_db: int = Field(default=1)
    redis_password: str = Field(default="")

    # Whether to use Redis rules cache (vs YAML file)
    use_redis_rules: bool = Field(default=True)

    # Decision engine rules config path (fallback if Redis unavailable)
    decision_engine_config: str = Field(
        default="/app/config/rules.yaml",
        alias="DECISION_ENGINE_CONFIG_PATH",
    )

    # Risk engine config path
    risk_engine_config: Optional[str] = Field(
        default="/app/config/risk_config.yaml",
        alias="RISK_ENGINE_CONFIG_PATH",
    )

    # Stock-service URL (for feedback data)
    stock_service_url: str = Field(default="http://stock-service:8081")

    # Output settings
    report_output_dir: str = Field(default="./reports")

    # Daemon mode settings
    daemon_interval: int = Field(default=300)  # 5 minutes


def load_settings(config_path: Optional[str] = None) -> ReportingSettings:
    """Load reporting settings."""
    if config_path is None:
        # Look for config in standard locations
        search_paths = [
            "config/reporting_config.yaml",
            "/etc/reporting-service/config.yaml",
        ]
        for path in search_paths:
            if os.path.exists(path):
                config_path = path
                break

    if config_path:
        return ReportingSettings.from_yaml(config_path)

    return ReportingSettings()
