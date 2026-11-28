"""
NMS Flora - Nightly Backup & Snapshot Verification (stdlib-only)

Runs a plain background thread (no APScheduler) that once per IST night:
1. Refreshes and verifies the local SQLite snapshot with ``PRAGMA integrity_check``.
2. Invokes ``rclone copy`` of ``local_data/`` and ``archive/`` to a configured
   remote (``NMS_FLORA_BACKUP_REMOTE``).
3. Alerts the owner via WhatsApp if snapshot verification or rclone fails.

Environment variables:
    NMS_FLORA_BACKUP_ENABLED    1/0 (default 1)
    NMS_FLORA_BACKUP_TIME       HH:MM IST (default 02:00)
    NMS_FLORA_BACKUP_INTERVAL   scheduler check seconds (default 60)
    NMS_FLORA_BACKUP_REMOTE     rclone remote target (e.g. gdrive:nms-flora-backups)
    NMS_FLORA_RCLONE_BIN        path to rclone executable (default: rclone)
    NMS_FLORA_OWNER_PHONE       owner WhatsApp phone for failure alerts
"""

import logging
import os
import sqlite3
import subprocess
import threading
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from core.clock import now as clock_now, now_iso, today_str
from core.preflight import get_owner_whatsapp_number
from core.whatsapp import WhatsAppCloudSender, WhatsAppError, normalize_phone

logger = logging.getLogger("nms_flora.backup")


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, default)).strip())
    except (TypeError, ValueError):
        return default


def backup_enabled() -> bool:
    return str(os.environ.get("NMS_FLORA_BACKUP_ENABLED", "1")).strip() != "0"


def verify_sqlite_integrity(db_path: str) -> Dict[str, Any]:
    """Runs ``PRAGMA integrity_check`` against a SQLite file."""
    if not db_path or not os.path.isfile(db_path):
        return {"ok": False, "details": f"SQLite file missing: {db_path}"}
    conn = sqlite3.connect(db_path, timeout=15.0)
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        messages = [str(r[0]) for r in rows] if rows else []
        ok = messages == ["ok"]
        return {"ok": ok, "details": "; ".join(messages) if messages else "empty result"}
    except Exception as exc:
        return {"ok": False, "details": str(exc)}
    finally:
        conn.close()


class NightlyBackupManager:
    """Manages verified snapshots, rclone copy, and failure alerting."""

    def __init__(
        self,
        db,
        archive_dir: Optional[str] = None,
        remote: Optional[str] = None,
        rclone_bin: Optional[str] = None,
        owner_phone: Optional[str] = None,
        runner: Optional[Callable[..., Any]] = None,
        sender=None,
    ):
        self.db = db
        self.archive_dir = os.path.abspath(
            archive_dir or os.environ.get("NMS_FLORA_ARCHIVE", "archive")
        )
        self.remote = remote if remote is not None else os.environ.get("NMS_FLORA_BACKUP_REMOTE", "").strip()
        self.rclone_bin = rclone_bin or os.environ.get("NMS_FLORA_RCLONE_BIN", "rclone").strip() or "rclone"
        self.owner_phone = (
            owner_phone
            if owner_phone is not None
            else get_owner_whatsapp_number()
        )
        self._runner = runner or subprocess.run
        self._injected_sender = sender
        self._lock = threading.Lock()
        self._last_run_date: Optional[str] = None
        self._last_result: Optional[Dict[str, Any]] = None

    def _sender(self):
        if self._injected_sender is not None:
            return self._injected_sender
        return WhatsAppCloudSender()

    def _backup_time_hm(self) -> tuple:
        raw = str(os.environ.get("NMS_FLORA_BACKUP_TIME", "02:00")).strip()
        try:
            parts = raw.split(":")
            hour = max(0, min(23, int(parts[0])))
            minute = max(0, min(59, int(parts[1]))) if len(parts) > 1 else 0
            return hour, minute
        except (ValueError, IndexError):
            return 2, 0

    def is_due(self, current: Optional[datetime] = None) -> bool:
        if not backup_enabled():
            return False
        now_dt = current or clock_now()
        today = now_dt.strftime("%Y-%m-%d")
        if self._last_run_date == today:
            return False
        target_h, target_m = self._backup_time_hm()
        return (now_dt.hour, now_dt.minute) >= (target_h, target_m)

    def _alert_owner(self, message: str) -> Dict[str, Any]:
        phone = normalize_phone(self.owner_phone or get_owner_whatsapp_number())
        sender = self._sender()
        if not phone:
            return {"alerted": False, "reason": "NMS_FLORA_OWNER_PHONE not configured."}
        if not getattr(sender, "configured", False):
            return {"alerted": False, "reason": "WhatsApp sender not configured."}
        try:
            res = sender.send_text(phone, message)
            return {"alerted": True, "result": res}
        except (WhatsAppError, Exception) as exc:
            logger.error("Failed to send backup failure alert via WhatsApp: %s", exc)
            return {"alerted": False, "error": str(exc)}

    def _snapshot_for_check(self) -> str:
        mirror = getattr(self.db, "mirror", None)
        if mirror is not None:
            mirror.force_snapshot()
            return mirror.snapshot_path
        return self.db.db_path

    def _run_rclone_copy(self, source_dir: str, dest_subdir: str) -> Dict[str, Any]:
        remote_root = (self.remote or os.environ.get("NMS_FLORA_BACKUP_REMOTE", "")).strip()
        if not remote_root:
            return {"skipped": True, "ok": True, "reason": "NMS_FLORA_BACKUP_REMOTE not configured."}
        if not source_dir or not os.path.isdir(source_dir):
            return {"skipped": True, "ok": True, "reason": f"Source folder missing: {source_dir}"}
        dest = f"{remote_root.rstrip('/')}/{dest_subdir}"
        cmd = [self.rclone_bin, "copy", source_dir, dest]
        try:
            proc = self._runner(cmd, capture_output=True, text=True, timeout=300, check=False)
            rc = getattr(proc, "returncode", 1)
            stderr = (getattr(proc, "stderr", "") or "").strip()
            stdout = (getattr(proc, "stdout", "") or "").strip()
            return {
                "skipped": False,
                "ok": rc == 0,
                "returncode": rc,
                "cmd": cmd,
                "stdout": stdout[:400],
                "stderr": stderr[:400],
            }
        except Exception as exc:
            return {"skipped": False, "ok": False, "cmd": cmd, "error": str(exc)}

    def run_backup_once(self, triggered_by: str = "NIGHTLY_SCHEDULER") -> Dict[str, Any]:
        """Creates/verifies snapshot, runs rclone copy, and alerts on failure."""
        with self._lock:
            started_at = now_iso()
            today = today_str()
            errors = []

            snapshot_path = None
            integrity = {"ok": False, "details": "not run"}
            try:
                snapshot_path = self._snapshot_for_check()
                integrity = verify_sqlite_integrity(snapshot_path)
                if not integrity["ok"]:
                    errors.append(f"Snapshot integrity check failed: {integrity['details']}")
            except Exception as exc:
                errors.append(f"Snapshot creation failed: {exc}")

            local_dir = getattr(self.db, "local_dir", None) or os.path.dirname(snapshot_path or self.db.db_path)
            rclone_local = self._run_rclone_copy(local_dir, "local_data")
            if not rclone_local.get("ok"):
                errors.append(
                    f"rclone local_data copy failed: {rclone_local.get('error') or rclone_local.get('stderr') or rclone_local.get('returncode')}"
                )

            rclone_archive = self._run_rclone_copy(self.archive_dir, "archive")
            if not rclone_archive.get("ok"):
                errors.append(
                    f"rclone archive copy failed: {rclone_archive.get('error') or rclone_archive.get('stderr') or rclone_archive.get('returncode')}"
                )

            ok = len(errors) == 0
            alert_info = None
            if not ok:
                alert_msg = (
                    f"[NMS Flora Backup Alert - {today}]\n"
                    f"Nightly backup failed:\n- " + "\n- ".join(errors)
                )
                alert_info = self._alert_owner(alert_msg)

            result = {
                "ok": ok,
                "started_at": started_at,
                "completed_at": now_iso(),
                "date": today,
                "triggered_by": triggered_by,
                "snapshot_path": snapshot_path,
                "integrity": integrity,
                "rclone_local_data": rclone_local,
                "rclone_archive": rclone_archive,
                "errors": errors,
                "alert": alert_info,
            }

            try:
                def log_work(conn):
                    self.db._log_audit(
                        conn,
                        "BACKUP_SUCCESS" if ok else "BACKUP_FAILED",
                        "BACKUP",
                        today,
                        f"Backup {'succeeded' if ok else 'failed'}: integrity={integrity.get('details')}; errors={errors}",
                        actor=triggered_by,
                    )
                self.db.run_write(log_work)
            except Exception as exc:
                logger.error("Failed to audit backup result: %s", exc)

            self._last_run_date = today
            self._last_result = result
            return result

    def status(self) -> Dict[str, Any]:
        target_h, target_m = self._backup_time_hm()
        return {
            "enabled": backup_enabled(),
            "schedule_ist": f"{target_h:02d}:{target_m:02d}",
            "remote_configured": bool(self.remote or os.environ.get("NMS_FLORA_BACKUP_REMOTE", "").strip()),
            "remote": self.remote or os.environ.get("NMS_FLORA_BACKUP_REMOTE", "").strip() or None,
            "last_run_date": self._last_run_date,
            "last_result": self._last_result,
        }


class BackupScheduler:
    """Plain-thread nightly backup scheduler (no APScheduler)."""

    def __init__(self, manager: NightlyBackupManager, interval: Optional[int] = None):
        self.manager = manager
        self.interval = interval or _env_int("NMS_FLORA_BACKUP_INTERVAL", 60)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "BackupScheduler":
        if self._thread and self._thread.is_alive():
            return self
        self._thread = threading.Thread(
            target=self._run, name="nms-flora-backup", daemon=True
        )
        self._thread.start()
        logger.info("Nightly backup scheduler started (interval=%ss)", self.interval)
        return self

    def _run(self) -> None:
        if self._stop.wait(5):
            return
        while not self._stop.is_set():
            try:
                if self.manager.is_due():
                    self.manager.run_backup_once()
            except Exception:
                logger.exception("Nightly backup scheduler iteration failed")
            if self._stop.wait(self.interval):
                break

    def stop(self) -> None:
        self._stop.set()


def start_backup_scheduler(manager: NightlyBackupManager, interval: Optional[int] = None):
    if not backup_enabled():
        logger.info("Nightly backup disabled by NMS_FLORA_BACKUP_ENABLED=0")
        return None
    return BackupScheduler(manager, interval=interval).start()
