"""Provider keys alone must never activate communications on a synthetic demo."""
import os

from app.config import is_demo_mode


def communication_enabled() -> bool:
    return not is_demo_mode() and os.getenv("CA360_ENABLE_COMMUNICATIONS") == "1"


def provider_setting(name: str) -> str:
    return os.getenv(name, "").strip() if communication_enabled() else ""
