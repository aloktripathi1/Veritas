"""Shared test helpers for the service layer."""
from dataclasses import replace

from veritas.config import settings_from_env


def dev_settings(**over):
    """Development settings (SQLite, no object storage) with overrides."""
    return replace(settings_from_env(), **over)
