# NMS Flora — Production Operations Runbook (Single-Node + S3 Backups)

**Bootstrap (zero manual steps beyond secrets):** `cp .env.example .env` → fill secrets → `docker compose up -d`  
**Verify node health:** `curl -fsS https://<domain>/api/health` · **Audit check:** `GET /api/audit/verify`

---

## 1. Daily Flow (Counter → Save → Owner Authenticate)
1. **Counter Entry (`#tab-daily`):** Operator verifies header chip is `ONLINE` and date matches IST (`server-time`). Select dealer (`Enter`), add varieties (`Gross` → auto `10-kg floor` Less → `Net × Rate`), press `Alt+N` for next dealer.
2. **Offline Resilience:** If Wi-Fi drops, entries queue locally (`📦 Queue: N`); printing and destructive actions stay locked until synced. On `409 stale`, resolve via the side-by-side Merge Conflict dialog.
3. **Counter Saves Batch:** At market close, counter clicks **Save & Finalize Day's Record** (`SAVED`). *(If still `DRAFT` at **10:00** or **20:00 IST**, server sends WhatsApp `daily_entry_reminder` to `OWNER_WHATSAPP_NUMBER`; Android triggers its exact daily alarm.)*
4. **Owner Authenticates (`#tab-owner`):** Owner reviews daily totals and taps **Owner Verify & Lock** (`AUTHENTICATED`). Any subsequent correction requires Owner Approval Queue (`#tab-approvals`) and writes a SHA-256 revision.

## 2. 15-Day Cycle Flow (H1: 1st–15th, H2: 16th–Month-End)
1. **Auto-Freeze:** At cycle end (+5 min IST grace), scheduler freezes immutable payloads (`payload_sha256`) and A4 PDFs (`pdf_sha256`), and raises a red **`cycle_ready`** badge in **Owner Console**.
2. **Print Pack:** Open **Print Center (`#tab-print`)** → ensure `🟢 Print Access Unlocked` → click **Print Full Cycle** (`GET /api/cycle/print-pack?cycle_key=...`) for one duplex-safe A4 PDF; dispatches mark `PRINTED`.
3. **WhatsApp Dispatch:** Scheduler uploads each PDF once via `POST /media` (cached by `pdf_sha256`) and sends UTILITY template `bill_cycle_statement` (Dealer, Cycle e.g. `Nov H1`, Net Amount).
4. **Verify Delivery Receipts:** Open **Cycle WhatsApp Bills (`#tab-dispatch`)** and confirm statuses transition `SENT` → `DELIVERED` / `READ`. Failed sends auto-retry 3× with backoff; `FAILED_MANUAL` alerts the owner on WhatsApp for manual phone/PDF action. Check **Owner Console** for monthly `messaging_costs`.

## 3. Recovery Flow (Snapshot Restore & Journal Replay)
- **Corrupted/Diverged SQLite on Live Node:**
  1. Restart app (`docker compose restart nms-flora`): **Startup Self-Heal** runs `PRAGMA integrity_check`, verifies `audit_events` hash chain, and replays any tail transactions from `/data/local_data/journal.jsonl`.
  2. If live DB is unrecoverable, stop app (`docker compose stop nms-flora`), replace `/data/nms_flora.db` with verified `/data/local_data/nms_flora_snapshot.db` (`sqlite3 ... "PRAGMA integrity_check;"`), and start (`docker compose start nms-flora`).
- **Full Node Loss (Restore from Restic S3 Backup):**
  ```bash
  docker compose stop nms-flora
  docker compose run --rm --entrypoint sh restic -c "restic snapshots && restic restore latest --target /restore_tmp"
  # Copy restored /restore_tmp/data/* into the nms_flora_data volume, verify PRAGMA integrity_check, then:
  docker compose up -d
  ```

## 4. First 7 Days Go-Live Checklist (Parallel-Run Before Retiring Paper)
- [ ] **Day 0:** `.env` populated, `docker compose up -d` healthy (`/api/health` = `ok`, HTTPS valid via Caddy, `restic` initial snapshot verified in S3, WhatsApp webhook & test template verified).
- [ ] **Days 1–7 Parallel Entry:** Record every sale in **both** the handwritten mandi book and NMS Flora (`#tab-daily`).
- [ ] **Daily Evening Reconciliation:** Compare NMS Flora **Total Gross, Less, Net, and ₹ Amount** against the paper book before Owner clicks **Verify & Lock (`AUTHENTICATED`)**.
- [ ] **Audit & Backup Spot-Check:** Confirm `GET /api/audit/verify` returns `valid: true` and `restic snapshots` shows last night's snapshot.
- [ ] **End-of-Cycle Gate (Day 15 / End-of-Month):** Complete **one full 15-day cycle end-to-end** (auto-freeze → `Print Full Cycle` A4 pack → WhatsApp `bill_cycle_statement` `DELIVERED` receipts → CSV archive SHA-256 verify) with zero discrepancies before retiring paper books.
