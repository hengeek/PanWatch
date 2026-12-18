"""Configure the reusable marketdata package for PanWatch's persistent state."""

import os
from pathlib import Path

from marketdata.request_policy import configure_request_state_dir
from src.platform.runtime.paths import get_data_dir


def configure_provider_request_state() -> Path:
    """Store pacing and circuit state beside other persistent market data."""
    path = Path(
        os.environ.get("PANWATCH_MARKETDATA_STATE_DIR")
        or (get_data_dir() / "marketdata-cache" / "provider-request-state")
    ).expanduser().resolve()
    os.environ["PANWATCH_MARKETDATA_STATE_DIR"] = str(path)
    configure_request_state_dir(path)
    return path
