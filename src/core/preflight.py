"""
NMS Flora - Production Pre-Flight Environment Validation

Validates required secrets and configuration on startup when strict pre-flight
mode is enabled (NMS_FLORA_PREFLIGHT_STRICT=1). Fails loudly listing every
missing or invalid variable so misconfigured containers never boot silently.
"""

import os
import re
from typing import Dict, List, Mapping, Optional


class PreflightConfigError(RuntimeError):
    """Raised when required production environment variables are missing or invalid."""

    def __init__(self, missing: List[str], invalid: Optional[List[str]] = None):
        self.missing = list(missing)
        self.invalid = list(invalid or [])
        parts = []
        if self.missing:
            parts.append("Missing required environment variables: " + ", ".join(self.missing))
        if self.invalid:
            parts.append("Invalid environment variables: " + "; ".join(self.invalid))
        super().__init__("PRE-FLIGHT CHECK FAILED: " + " | ".join(parts))


REQUIRED_SECRET_VARS = (
    "NMS_FLORA_WHATSAPP_TOKEN",
    "NMS_FLORA_WHATSAPP_PHONE_ID",
    "WHATSAPP_TEMPLATE_NAMES",
    "BACKUP_S3_BUCKET",
    "BACKUP_S3_ENDPOINT",
    "BACKUP_S3_ACCESS_KEY_ID",
    "BACKUP_S3_SECRET_ACCESS_KEY",
    "RESTIC_REPOSITORY",
    "RESTIC_PASSWORD",
    "NMS_FLORA_PUBLIC_URL",
    "OWNER_WHATSAPP_NUMBER",
)

REQUIRED_TEMPLATES = ("bill_cycle_statement", "daily_entry_reminder")


def get_owner_whatsapp_number(env: Optional[Mapping[str, str]] = None) -> str:
    src = env if env is not None else os.environ
    return (
        (src.get("OWNER_WHATSAPP_NUMBER") or "").strip()
        or (src.get("NMS_FLORA_OWNER_PHONE") or "").strip()
    )


def parse_whatsapp_template_names(env: Optional[Mapping[str, str]] = None) -> List[str]:
    src = env if env is not None else os.environ
    raw = (src.get("WHATSAPP_TEMPLATE_NAMES") or "").strip()
    if not raw:
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def validate_preflight_env(
    env: Optional[Mapping[str, str]] = None,
    strict: Optional[bool] = None,
) -> Dict[str, object]:
    """Validates required deployment variables. Raises PreflightConfigError if strict."""
    src = env if env is not None else os.environ
    if strict is None:
        strict = str(src.get("NMS_FLORA_PREFLIGHT_STRICT", "0")).strip().lower() in (
            "1", "true", "yes", "on",
        )

    missing: List[str] = []
    invalid: List[str] = []

    for var in REQUIRED_SECRET_VARS:
        if var == "OWNER_WHATSAPP_NUMBER":
            val = get_owner_whatsapp_number(src)
        else:
            val = (src.get(var) or "").strip()
        if not val:
            missing.append(var)

    pub_url = (src.get("NMS_FLORA_PUBLIC_URL") or "").strip()
    if pub_url and not pub_url.startswith(("http://", "https://")):
        invalid.append("NMS_FLORA_PUBLIC_URL must start with http:// or https://")

    owner_num = get_owner_whatsapp_number(src)
    if owner_num:
        digits = re.sub(r"\D", "", owner_num)
        if len(digits) < 10:
            invalid.append("OWNER_WHATSAPP_NUMBER must contain at least 10 digits")

    templates = parse_whatsapp_template_names(src)
    if templates:
        missing_tpls = [t for t in REQUIRED_TEMPLATES if t not in templates]
        if missing_tpls:
            invalid.append(
                "WHATSAPP_TEMPLATE_NAMES missing required template(s): " + ", ".join(missing_tpls)
            )

    ok = len(missing) == 0 and len(invalid) == 0
    if not ok and strict:
        raise PreflightConfigError(missing, invalid)

    return {
        "ok": ok,
        "strict": strict,
        "missing": missing,
        "invalid": invalid,
        "templates": templates,
    }
