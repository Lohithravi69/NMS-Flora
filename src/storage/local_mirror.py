"""
NMS Flora - Portable Local Mirror
Dual persistence so committed data exists in TWO independent places:

1. The live SQLite ledger (``nms_flora.db``).
2. A readable, portable folder (default ``local_data/``) containing:
   - ``journal.jsonl``          append-only event log, one JSON object per line
   - ``nms_flora_snapshot.db``  atomically replaced portable SQLite copy
   - ``snapshots/nms_flora_YYYY-MM-DD.db``  one rolling snapshot per day
   - ``journal.state.json``     cursor used to avoid re-appending events

The journal is append-only and fsynced after every committed write. The
snapshot is written with SQLite's online backup API to a temp file and then
atomically renamed, so a power cut can never leave a half-written copy.

Copy the whole ``local_data`` folder to another laptop/tablet/PC to move the
business data. Nothing here ever deletes a committed ledger row.
"""

import json
import logging
import os
import shutil
import sqlite3
import stat
import threading
from typing import Dict, Any, List

from core.clock import now_iso, today_str

logger = logging.getLogger("nms_flora.mirror")

JOURNAL_VERSION = 1


class LocalMirror:
    """Maintains the append-only journal and portable database snapshot."""

    JOURNAL_NAME = "journal.jsonl"
    SNAPSHOT_NAME = "nms_flora_snapshot.db"
    STATE_NAME = "journal.state.json"
    SNAPSHOTS_DIR = "snapshots"

    def __init__(self, db_manager, local_dir: str, auto_sync: bool = True):
        self.db = db_manager
        self.local_dir = os.path.abspath(local_dir)
        self.journal_path = os.path.join(self.local_dir, self.JOURNAL_NAME)
        self.snapshot_path = os.path.join(self.local_dir, self.SNAPSHOT_NAME)
        self.state_path = os.path.join(self.local_dir, self.STATE_NAME)
        self.snapshots_dir = os.path.join(self.local_dir, self.SNAPSHOTS_DIR)

        os.makedirs(self.local_dir, exist_ok=True)
        os.makedirs(self.snapshots_dir, exist_ok=True)
        self._lock = threading.RLock()
        self._last_audit_rowid, self._journal_entries = self._read_state()

        # Backfill anything committed before the mirror existed, then keep the
        # snapshot fresh from the first run onwards.
        if auto_sync:
            try:
                self.sync()
            except Exception as exc:  # never block the app from starting
                logger.error("Initial local mirror sync failed: %s", exc)

    # ------------------------------------------------------------------ state
    def _read_state(self):
        try:
            with open(self.state_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError, TypeError):
            # A missing/corrupt cursor must never cause the old journal to be
            # mixed with a fresh replay. Preserve it and start a clean one.
            self._archive_stale_journal()
            return 0, 0

        if data.get('db_id') and data.get('db_id') != getattr(self.db, 'db_id', None):
            self._archive_stale_journal()
            self._last_audit_rowid = 0
            self._journal_entries = 0
            try:
                self._write_state()
            except OSError:
                pass
            return 0, 0

        last_rowid = int(data.get('last_audit_rowid', 0))
        entries = int(data.get('journal_entries', 0))

        # Crash recovery: the journal is fsynced before the state cursor is
        # updated. If the process died in between, trust the journal tail so
        # the same audit events are never appended twice.
        tail_rowid = self._read_last_journal_rowid()
        if tail_rowid > last_rowid:
            entries += tail_rowid - last_rowid
            last_rowid = tail_rowid
        return last_rowid, entries

    def _read_last_journal_rowid(self) -> int:
        """Reads the highest audit rowid already present in the journal tail."""
        self._repair_partial_tail()
        try:
            size = os.path.getsize(self.journal_path)
        except OSError:
            return 0
        if size <= 0:
            return 0
        try:
            with open(self.journal_path, 'rb') as f:
                f.seek(max(0, size - 131072))
                chunk = f.read().decode('utf-8', errors='ignore')
        except OSError:
            return 0
        for line in reversed(chunk.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                return int(json.loads(line).get('audit_rowid', 0))
            except (ValueError, TypeError, json.JSONDecodeError):
                continue
        return 0

    def _repair_partial_tail(self) -> None:
        """Drops only an incomplete final JSON line left by a power cut.

        Complete journal records are never modified. A crash in the middle of
        an append can leave a partial line that would otherwise swallow the
        next record.
        """
        try:
            with open(self.journal_path, 'rb+') as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                if size == 0:
                    return
                f.seek(size - 1)
                if f.read(1) == b'\n':
                    return
                start = max(0, size - 8 * 1024 * 1024)
                f.seek(start)
                chunk = f.read(size - start)
                idx = chunk.rfind(b'\n')
                f.truncate(start + idx + 1 if idx >= 0 else 0)
                logger.warning("Removed an incomplete trailing journal record.")
        except OSError:
            pass

    def _archive_stale_journal(self):
        """Moves (never deletes) a journal belonging to a previous database."""
        if os.path.exists(self.journal_path) and os.path.getsize(self.journal_path) > 0:
            stamp = now_iso().replace(':', '').replace('+', '_')
            archived = f"{self.journal_path}.previous-{stamp}"
            try:
                os.replace(self.journal_path, archived)
                logger.warning("Previous journal preserved at %s", archived)
            except OSError:
                pass

    def _write_state(self):
        tmp = self.state_path + '.tmp'
        payload = {
            'db_id': getattr(self.db, 'db_id', None),
            'last_audit_rowid': self._last_audit_rowid,
            'journal_entries': self._journal_entries,
            'updated_at': now_iso(),
        }
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_path)

    @staticmethod
    def _chmod_owner_only(path: str) -> None:
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass

    # ---------------------------------------------------------------- journal
    def _read_new_audit_rows(self):
        conn = sqlite3.connect(self.db.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 30000")
            return conn.execute(
                "SELECT rowid, * FROM audit_events WHERE rowid > ? ORDER BY rowid ASC",
                (self._last_audit_rowid,),
            ).fetchall(), conn
        except Exception:
            conn.close()
            raise

    def _append_journal(self, records: List[Dict[str, Any]]) -> None:
        if not records:
            return
        with open(self.journal_path, 'a', encoding='utf-8') as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self._chmod_owner_only(self.journal_path)

    def sync(self) -> Dict[str, Any]:
        """Appends any new committed events to the journal and refreshes the snapshot."""
        with self._lock:
            rows, conn = self._read_new_audit_rows()
            try:
                if rows:
                    captured_at = now_iso()
                    records = []
                    for row in rows:
                        rec = {
                            'journal_version': JOURNAL_VERSION,
                            'captured_at': captured_at,
                            'audit_rowid': row['rowid'],
                            'event_id': row['event_id'],
                            'event_type': row['event_type'],
                            'entity_type': row['entity_type'],
                            'entity_id': row['entity_id'],
                            'actor': row['actor'],
                            'details': row['details'],
                            'created_at': row['created_at'],
                            'record_hash': row['record_hash'],
                            'transaction': None,
                        }
                        if row['entity_type'] == 'TRANSACTION':
                            try:
                                rec['transaction'] = self.db._snapshot_transaction(
                                    conn.cursor(), row['entity_id']
                                )
                            except Exception:
                                rec['transaction'] = None
                        records.append(rec)

                    self._append_journal(records)
                    self._last_audit_rowid = rows[-1]['rowid']
                    self._journal_entries += len(records)
                    self._write_state()
            finally:
                conn.close()

            self._write_snapshot()
            return self.status()

    # --------------------------------------------------------------- snapshot
    def _write_snapshot(self) -> None:
        os.makedirs(self.local_dir, exist_ok=True)
        os.makedirs(self.snapshots_dir, exist_ok=True)
        tmp = self.snapshot_path + '.tmp'
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

        src = sqlite3.connect(self.db.db_path, timeout=30.0)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()

        os.replace(tmp, self.snapshot_path)
        self._chmod_owner_only(self.snapshot_path)

        # One rolling portable copy per business day, replaced atomically.
        daily = os.path.join(self.snapshots_dir, f"nms_flora_{today_str()}.db")
        daily_tmp = daily + '.tmp'
        shutil.copyfile(self.snapshot_path, daily_tmp)
        os.replace(daily_tmp, daily)
        self._chmod_owner_only(daily)

    def force_snapshot(self) -> Dict[str, Any]:
        """Writes a fresh portable snapshot immediately (used by the UI button)."""
        with self._lock:
            self._write_snapshot()
            return self.status()

    # ----------------------------------------------------------------- status
    def status(self) -> Dict[str, Any]:
        def _size(path):
            try:
                return os.path.getsize(path)
            except OSError:
                return 0

        def _mtime(path):
            try:
                return os.path.getmtime(path)
            except OSError:
                return None

        return {
            'local_dir': self.local_dir,
            'journal_path': self.journal_path,
            'journal_entries': self._journal_entries,
            'journal_size_bytes': _size(self.journal_path),
            'snapshot_path': self.snapshot_path,
            'snapshot_size_bytes': _size(self.snapshot_path),
            'snapshot_updated_at': _mtime(self.snapshot_path),
            'snapshots_dir': self.snapshots_dir,
            'last_audit_rowid': self._last_audit_rowid,
            'dual_storage': True,
        }
