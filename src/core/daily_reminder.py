"""
NMS Flora - Daily Owner Entry Reminder Scheduler (stdlib-only)

Checks IST clock on a plain background thread:
- If 10:00 IST has passed and today's daily batch != SAVED (and != AUTHENTICATED),
  sends the owner WhatsApp template 'daily_entry_reminder'.
- If 20:00 IST has passed and today's daily batch is still unsaved, sends
  'daily_entry_reminder' again.

Environment variables:
    NMS_FLORA_DAILY_REMINDER_ENABLED   1/0 (default 1)
    NMS_FLORA_DAILY_REMINDER_INTERVAL  poll interval seconds (default 60)
    NMS_FLORA_OWNER_PHONE              owner WhatsApp number
    NMS_FLORA_REMINDER_TEMPLATE        template name (default: daily_entry_reminder)
"""

import logging
import os
import threading
from datetime import datetime
from typing import Any, Dict, Optional

from core.clock import get_timezone, now as clock_now, now_iso
from core.preflight import get_owner_whatsapp_number, parse_whatsapp_template_names
from core.whatsapp import (
    DEFAULT_REMINDER_TEMPLATE,
    WhatsAppCloudSender,
    WhatsAppError,
    normalize_phone,
)

logger = logging.getLogger("nms_flora.daily_reminder")

REMINDER_SLOTS = (
    ("10:00", 10, 0),
    ("20:00", 20, 0),
)


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, default)).strip())
    except (TypeError, ValueError):
        return default


def reminders_enabled() -> bool:
    return str(os.environ.get("NMS_FLORA_DAILY_REMINDER_ENABLED", "1")).strip() != "0"


class DailyReminderManager:
    """Sends 10:00 and 20:00 IST WhatsApp reminders when daily batch is unsaved."""

    def __init__(self, db, sender=None, owner_phone: Optional[str] = None):
        self.db = db
        self._injected_sender = sender
        self.owner_phone = owner_phone
        self._lock = threading.Lock()

    def _sender(self):
        if self._injected_sender is not None:
            return self._injected_sender
        return WhatsAppCloudSender()

    def _resolve_owner_phone(self) -> Optional[str]:
        raw = self.owner_phone if self.owner_phone is not None else get_owner_whatsapp_number()
        return normalize_phone(raw)

    def _already_sent(self, batch_date: str, slot: str) -> bool:
        with self.db.get_connection() as conn:
            row = conn.execute(
                "SELECT status FROM daily_reminder_log WHERE batch_date = ? AND slot = ?",
                (batch_date, slot),
            ).fetchone()
            return row is not None and row["status"] == "SENT"

    def _record_log(
        self,
        batch_date: str,
        slot: str,
        status: str,
        message_id: Optional[str] = None,
        details: str = "",
    ) -> None:
        stamp = now_iso()

        def work(conn):
            conn.execute(
                """
                INSERT OR REPLACE INTO daily_reminder_log (
                    batch_date, slot, sent_at, status, provider_message_id
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (batch_date, slot, stamp, status, message_id),
            )
            self.db._log_audit(
                conn,
                "DAILY_ENTRY_REMINDER",
                "DAILY_BATCH",
                batch_date,
                f"Slot {slot} reminder status={status}. {details}".strip(),
                actor="REMINDER_SCHEDULER",
            )

        self.db.run_write(work)

    def check_and_send(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Checks IST time & daily batch status, sending 10:00 / 20:00 reminders."""
        if not reminders_enabled():
            return {"enabled": False, "sent": []}

        with self._lock:
            current = now or clock_now()
            if current.tzinfo is None:
                current = current.replace(tzinfo=get_timezone())
            else:
                current = current.astimezone(get_timezone())

            batch_date = current.strftime("%Y-%m-%d")
            batch = self.db.get_daily_batch(batch_date)
            batch_status = (batch.get("status") or "DRAFT").upper()

            if batch_status in ("SAVED", "AUTHENTICATED"):
                return {
                    "enabled": True,
                    "batch_date": batch_date,
                    "batch_status": batch_status,
                    "sent": [],
                    "skipped_reason": "Daily batch already saved.",
                }

            due_slots = [
                slot
                for slot, hour, minute in REMINDER_SLOTS
                if (current.hour, current.minute) >= (hour, minute)
                and not self._already_sent(batch_date, slot)
            ]
            if not due_slots:
                return {
                    "enabled": True,
                    "batch_date": batch_date,
                    "batch_status": batch_status,
                    "sent": [],
                }

            owner_phone = self._resolve_owner_phone()
            sender = self._sender()
            template_name = (
                os.environ.get("NMS_FLORA_REMINDER_TEMPLATE")
                or DEFAULT_REMINDER_TEMPLATE
            ).strip()

            results = []
            for slot in due_slots:
                if not owner_phone:
                    self._record_log(batch_date, slot, "SKIPPED_NO_PHONE", details="NMS_FLORA_OWNER_PHONE not set")
                    results.append({"slot": slot, "status": "SKIPPED_NO_PHONE"})
                    continue
                if not getattr(sender, "configured", False):
                    self._record_log(batch_date, slot, "PENDING_CONFIG", details="WhatsApp not configured")
                    results.append({"slot": slot, "status": "PENDING_CONFIG"})
                    continue
                try:
                    components = [
                        {
                            "type": "body",
                            "parameters": [
                                {"type": "text", "text": batch_date},
                                {"type": "text", "text": f"{slot} IST"},
                                {"type": "text", "text": batch_status},
                            ],
                        }
                    ]
                    resp = sender.send_template(
                        owner_phone,
                        template_name,
                        language_code="en",
                        components=components,
                    )
                    msg_id = (resp or {}).get("message_id")
                    self._record_log(batch_date, slot, "SENT", message_id=msg_id)
                    results.append({"slot": slot, "status": "SENT", "message_id": msg_id})
                except (WhatsAppError, Exception) as exc:
                    self._record_log(batch_date, slot, "FAILED", details=str(exc)[:300])
                    results.append({"slot": slot, "status": "FAILED", "error": str(exc)[:300]})

            return {
                "enabled": True,
                "batch_date": batch_date,
                "batch_status": batch_status,
                "sent": results,
            }

    def status(self) -> Dict[str, Any]:
        today = clock_now().strftime("%Y-%m-%d")
        with self.db.get_connection() as conn:
            rows = conn.execute(
                "SELECT slot, sent_at, status, provider_message_id FROM daily_reminder_log "
                "WHERE batch_date = ? ORDER BY slot ASC",
                (today,),
            ).fetchall()
        return {
            "enabled": reminders_enabled(),
            "date": today,
            "owner_phone_set": bool(self._resolve_owner_phone()),
            "slots": ["10:00", "20:00"],
            "today_logs": [dict(r) for r in rows],
        }


class DailyReminderScheduler:
    """Plain background thread checking 10:00 and 20:00 IST reminders."""

    def __init__(self, manager: DailyReminderManager, interval: Optional[int] = None):
        self.manager = manager
        self.interval = interval or _env_int("NMS_FLORA_DAILY_REMINDER_INTERVAL", 60)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "DailyReminderScheduler":
        if self._thread and self._thread.is_alive():
            return self
        self._thread = threading.Thread(
            target=self._run, name="nms-flora-daily-reminder", daemon=True
        )
        self._thread.start()
        logger.info("Daily reminder scheduler started (interval=%ss)", self.interval)
        return self

    def _run(self) -> None:
        if self._stop.wait(4):
            return
        while not self._stop.is_set():
            try:
                self.manager.check_and_send()
            except Exception:
                logger.exception("Daily reminder scheduler iteration failed")
            if self._stop.wait(self.interval):
                break

    def stop(self) -> None:
        self._stop.set()


def start_daily_reminder_scheduler(manager: DailyReminderManager, interval: Optional[int] = None):
    if not reminders_enabled():
        logger.info("Daily reminder scheduler disabled by NMS_FLORA_DAILY_REMINDER_ENABLED=0")
        return None
    return DailyReminderScheduler(manager, interval=interval).start()
