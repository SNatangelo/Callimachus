# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional AI summaries derived from authenticated deterministic reports."""

from .config import (
    DEFAULT_CONFIG,
    ENV_CONFIG,
    SummaryConfigError,
    load_run_summary_config,
    summary_config_from_environment,
    write_run_summary_config,
)
from .artifact_io import SummaryGenerationError
from .publish import generate_summary
from .selection import ReportChoice, page_has_summary, report_to_open

__all__ = [
    "DEFAULT_CONFIG",
    "ENV_CONFIG",
    "ReportChoice",
    "SummaryConfigError",
    "SummaryGenerationError",
    "generate_summary",
    "load_run_summary_config",
    "page_has_summary",
    "report_to_open",
    "summary_config_from_environment",
    "write_run_summary_config",
]
