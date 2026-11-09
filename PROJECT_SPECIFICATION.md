NMS FLORA

Complete Project Architecture & Development Specification

PRD • TRD • 7 Architectures • App Flow • UI/UX Brief • Database Schema • Security • Implementation Plan

Version 1.0 | Prepared 24 October 2026
Purpose: Digitize daily flower transaction books while preserving owner-controlled changes and protected billing-cycle archives.


# Document Control



| Item | Specification |
| --- | --- |
| Project | NMS Flora |
| Document | Master development specification |
| Version | 1.0 — initial development baseline |
| Product type | Web-based flower transaction and billing-record management system |
| Primary users | Owner, data-entry operators, authorized staff, read-only reviewers |
| Status | Ready for technical planning; business rules marked TBD must be confirmed before production |



# Contents

- 1. Executive summary and confirmed business workflow
- 2. Project Requirements Document (PRD)
- 3. Seven-architecture blueprint
- 4. Technical Requirements Document (TRD)
- 5. Application flows and screen-by-screen behavior
- 6. UI/UX design brief
- 7. Database model and schema blueprint
- 8. Owner approval, audit, and immutable archive policy
- 9. 15-day CSV export and encrypted file area
- 10. Testing and acceptance criteria
- 11. Implementation roadmap and release gates
- 12. Open decisions to confirm from the current paper books

# 1. Executive Summary

NMS Flora will replace the current handwritten daily customer and dealer bill books with a searchable digital system. When a user records a daily transaction, the system saves it under the selected party type (Customer or Dealer), records the date, flower variety, original quantity, rate, quantity reduction, billable quantity, and calculated amount. The same entry must not need to be manually copied into separate registers.

The system will support fixed billing periods: the 1st through the 15th, and the 16th through the last calendar day of each month. It will produce CSV snapshots for each period in a protected encrypted archive. Billing details may be changed only with owner approval. Changes must be audited, and existing archived CSV files must never be silently overwritten or deleted through normal application operations.


## 1.1 Confirmed business example



| Field | Example value |
| --- | --- |
| Party | Lohith |
| Party type | Customer |
| Flower | Small Rose |
| Original quantity | 50 kg |
| Rate | ₹120 per kg |
| Reduction example | 1 kg for every 10 kg = 5 kg reduction on 50 kg |
| Billable quantity | 45 kg |
| Amount | 45 × ₹120 = ₹5,400 |


The system must store original quantity and reduction separately, rather than storing only the reduced quantity. **Confirmed reduction rule**: Reduction applies strictly in whole 10 kg blocks with no decimal reductions (`reduction_quantity = floor(original_quantity / 10)`). For example, any quantity from 50 kg to 59 kg receives exactly 5 kg reduction (e.g., 55 kg original receives 5 kg reduction, leaving 50 kg billable).


## 1.2 Core product rules

- Daily transactions are the core scope; a separate invoice for every daily entry is not required for the initial release.
- Customer and dealer registers are separate and automatically updated from the same daily-entry workflow.
- Existing customer, dealer, and flower records must appear in autocomplete while the user types.
- New customers, dealers, and flower varieties can be registered from the entry flow when authorized.
- The owner must approve changes to existing billing details.
- Archived CSV files are immutable snapshots: a new version is created after an approved change when a refreshed export is required.
- No normal user or application role can delete or overwrite committed ledger records or archived files.
- No system can honestly guarantee survival against every event; independent backups, retention controls, and tested recovery are required.

# 2. Project Requirements Document (PRD)


## 2.1 Goals

- Replace handwritten daily entry with a fast digital bill-book workflow.
- Automatically maintain separate customer and dealer histories.
- Apply the business's quantity-reduction calculation consistently.
- Provide first-character and partial-name search for parties and flower varieties.
- Group records into 1st–15th and 16th–month-end periods.
- Generate one CSV snapshot for each billing period, with separate reports available by party type or party.
- Require owner approval before changing existing billing data.
- Protect archived files using encryption, access controls, retention safeguards, and independent backups.

## 2.2 Functional requirements



| ID | Requirement | Expected behavior |
| --- | --- | --- |
| FR-01 | Customer management | Create and search customers; archive rather than physically delete referenced records. |
| FR-02 | Dealer management | Create and search dealers independently from customers. |
| FR-03 | Flower varieties | Add and search varieties; store unit and optional current suggested rate. |
| FR-04 | Daily entry | Record date, party, flower, original quantity, rate, reduction, billable quantity, and amount. |
| FR-05 | Calculation | Calculate and validate totals on the backend using decimal arithmetic. |
| FR-06 | Autocomplete | Show suggestions as the user types; allow selecting existing records or starting a new-record form. |
| FR-07 | Party separation | Customer entries appear in customer history; dealer entries appear in dealer history. |
| FR-08 | Billing periods | Assign records to 1–15 or 16–month-end based on transaction date and business timezone. |
| FR-09 | Search | Search by party, flower, date, month, year, period, and transaction ID. |
| FR-10 | Owner approval | Changes to existing billing details require owner approval before application. |
| FR-11 | CSV archive | Generate cycle CSV snapshots; encrypt, version, audit, and protect files from normal deletion/overwrite. |
| FR-12 | Audit | Preserve requester, approver, reason, old/new values, timestamps, and affected record. |
| FR-13 | Corrections | Preserve the original record and create linked correction events or versions. |
| FR-14 | Recovery | Back up database and archive; periodically verify restoration. |
| FR-15 | Future printing | Allow later generation of customer/dealer bills and a combined report matching supplied paper layouts. |
| FR-16 | Bill & Acknowledgment Status | Track transaction status (PENDING, ACKNOWLEDGED, BILLED, SETTLED) and payment type (CASH, CREDIT) across both customer and dealer registers for clear verification and accountability. |
| FR-17 | Multi-Device Responsive UI | Flawless responsive layout across Laptop (dense keyboard-driven), Tablet (touch counter mode), and Mobile (card/drawer view). |
| FR-18 | Arbitrary Date Selection | Record transactions for any selected calendar date; automatically routes record into the appropriate 1st–15th or 16th–month-end cycle. |
| FR-19 | Customer Inward Lot Split Allocation | When a customer brings a flower quantity (e.g., 55 kg), allow splitting it across multiple dealers (e.g., 5 kg, 20 kg, 30 kg) with individual rates, automatically generating dealer billing entries without duplicate entry. |



## 2.3 Initial release scope

- Login and owner/data-entry roles.
- Customer and dealer master records.
- Flower variety master records.
- Daily transaction entry and calculation.
- Autocomplete search.
- Separate customer/dealer registers and historical search.
- Owner-approved change requests.
- Automatic billing-period classification.
- CSV generation and encrypted archive.
- Audit log, integrity checks, and backup workflow.

## 2.4 Not included unless later approved

- Inventory/stock-on-hand management.
- Supplier purchasing and warehouse management.
- Payment gateway integration.
- Tax filing automation or assumptions about tax treatment.
- AI forecasting and analytics.
- Native Android/iOS applications.
- Accounting software integration.

# 3. Seven-Architecture Blueprint

The seven architectures are logical views of one product. For the initial release, use a modular monolith instead of microservices.


## Architecture 1 — Overall system

- Browser UI (React) → authenticated REST API (Spring Boot) → PostgreSQL.
- Backend modules: authentication, customers, dealers, flowers, transactions, calculation, approval workflow, period reports, CSV export, audit, and backup monitoring.
- Protected file storage is separate from the main database and is accessed only through an authorized backend service.
- No frontend or normal operator connects directly to PostgreSQL or the storage bucket.

## Architecture 2 — UI/UX

- Primary screens: Dashboard, Daily Entry, Customers, Dealers, Flower Varieties, History, Change Requests, Billing Periods, CSV Archive, Audit, and Settings.
- Daily entry should minimize clicks and support keyboard navigation.
- Show original quantity, reduction, billable quantity, rate, and total together.
- Committed records are read-only; users request a change instead of editing in place.
- Owner screen shows pending requests with old value, proposed value, reason, requester, affected party, and period.

## Architecture 3 — Frontend

- Recommended stack: React, TypeScript, Vite, Tailwind CSS, shadcn/ui, React Hook Form, Zod, TanStack Query, React Router, and TanStack Table.
- Frontend responsibilities: forms, autocomplete, calculation preview, validation feedback, tables, filters, owner approval UI, and export download requests.
- Frontend totals are previews only. The backend recalculates and validates before saving.
- Use debounced autocomplete, keyboard selection, loading states, and duplicate-submission prevention.

## Architecture 4 — Backend

- Recommended stack: Java 21, Spring Boot, Spring Security, Spring Data/JDBC, Flyway, Jakarta Validation, OpenAPI, JUnit 5, and Testcontainers.
- Use service modules for party records, flower catalog, transaction writes, calculation policy, owner approvals, period grouping, CSV generation, and audit.
- Expose narrowly scoped APIs; do not expose arbitrary database mutations.
- A transaction-write service must validate the party type, references, quantity policy, rate, totals, idempotency key, and date/period.

## Architecture 5 — Database and integrity

- Use PostgreSQL with foreign keys, check constraints, indexes, controlled roles, and migrations.
- Keep customer and dealer master data separate. Each transaction must reference exactly one party type.
- Store immutable transaction snapshots and calculation-policy version.
- Database triggers reject UPDATE/DELETE on committed ledger tables for normal paths; application role must not own tables or alter schema.
- Use append-only audit events, cryptographic hashes/checkpoints, and external copies to make tampering detectable.

## Architecture 6 — Billing periods and file output

- Period 1: day 1 through day 15. Period 2: day 16 through the last calendar day.
- Create a cycle record and generate a deterministic CSV snapshot of included transactions.
- Use a stable column order and UTF-8 encoding; document delimiter, decimal, date, and currency formats.
- Create a new archive version after an approved change affects a previously exported period; never replace the old file.
- Exact printable bill layout remains pending receipt of the current paper customer and dealer bill-book samples.

## Architecture 7 — Deployment, security, and operations

- Use Docker for repeatable deployment; separate production and staging environments.
- Use TLS, managed secrets, least privilege, MFA for owner/admin, monitoring, and security logs.
- Store encrypted archive files in separate storage with independent credentials and retention lock/WORM controls where supported.
- Back up PostgreSQL using base backups plus WAL archiving; maintain off-site copies and test restore.
- Monitor failed exports, integrity mismatches, unauthorized access attempts, and backup failures.

# 4. Technical Requirements Document (TRD)


## 4.1 Stack summary



| Layer | Recommended tool | Reason |
| --- | --- | --- |
| UI/UX | Figma | Wireframes, user flows, and paper-bill reference layout. |
| Frontend | React + TypeScript + Vite | Maintainable interactive web interface. |
| UI styling | Tailwind CSS + shadcn/ui | Consistent responsive controls. |
| Forms | React Hook Form + Zod | Form state and client-side validation. |
| API state | TanStack Query | Request lifecycle and cache handling. |
| Backend | Java 21 + Spring Boot | Business rules, security, APIs, and jobs. |
| Security | Spring Security | Authentication and authorization. |
| Database | PostgreSQL | Relational consistency and transactional storage. |
| Migrations | Flyway | Controlled schema changes. |
| Tests | JUnit 5, Testcontainers, Playwright | Unit, database integration, and browser testing. |
| API docs | OpenAPI | Contract documentation. |
| Deployment | Docker | Reproducible runtime. |
| File storage | Encrypted object storage with retention controls | Protected CSV archive and off-site backup. |



## 4.2 Suggested repository layout

```text
nms-flora/
  frontend/
    src/app/
    src/components/
    src/features/{customers,dealers,flowers,transactions,history,approvals,archive}/
    src/services/
    src/types/
    tests/
  backend/
    src/main/java/.../
      auth/
      customers/
      dealers/
      flowers/
      transactions/
      calculation/
      approvals/
      billingperiods/
      exports/
      audit/
      operations/
    src/main/resources/db/migration/
    src/test/
  deployment/
    docker-compose.yml
    monitoring/
  docs/
    PRD.md
    TRD.md
    APP_FLOW.md
    UI_UX_BRIEF.md
    DATABASE_SCHEMA.md
    IMPLEMENTATION_PLAN.md
```


## 4.3 API outline



| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | /api/customers/search?q=lo | Autocomplete customer search |
| POST | /api/customers | Create customer |
| GET | /api/dealers/search?q=ku | Autocomplete dealer search |
| POST | /api/dealers | Create dealer |
| GET | /api/flowers/search?q=sm | Autocomplete flower search |
| POST | /api/flowers | Create flower variety |
| POST | /api/transactions | Create a daily transaction |
| GET | /api/transactions | Search historical transactions |
| GET | /api/parties/{type}/{id}/transactions | View party register |
| PATCH | /api/transactions/{id}/acknowledge | Record customer or dealer bill acknowledgment |
| PATCH | /api/transactions/{id}/status | Update bill status (PENDING, ACKNOWLEDGED, SETTLED) |
| POST | /api/change-requests | Submit a proposed update |
| GET | /api/change-requests?status=PENDING | Owner's approval queue |
| POST | /api/change-requests/{id}/approve | Approve a request |
| POST | /api/change-requests/{id}/reject | Reject a request |
| GET | /api/billing-periods | List billing cycles |
| POST | /api/billing-periods/{id}/exports | Generate a cycle CSV snapshot |
| GET | /api/archive/{fileId}/download | Authorized archive download |
| GET | /api/audit-events | Search audit events |



## 4.4 API and data rules

- All write requests require authentication and authorization.
- Use idempotency keys for transaction creation so a retry cannot create duplicate entries.
- Validate all identifiers, date boundaries, quantity, rate, reduction, and amount on the server.
- Use decimal numeric types for quantity and money; never use binary floating-point for financial calculations.
- Return a permanent transaction ID after successful commit.
- Use pagination for history and search results.
- Do not return storage credentials or encryption keys to the browser.
- Owner approval must be enforced server-side and recorded in the database.

# 5. Application Flows


## 5.1 Daily transaction flow

Login
  -> Dashboard
  -> Daily Entry
  -> Choose Customer or Dealer
  -> Type name; select autocomplete result OR register new party
  -> Type flower; select result OR register new variety
  -> Enter date, original quantity, and rate
  -> Backend calculation preview: reduction, billable quantity, amount
  -> Review
  -> Save
  -> Backend validates and commits
  -> Transaction ID shown
  -> Bill status set to PENDING (Credit/Cash tagged)
  -> Party acknowledges entry (in-person/slip) -> Status updated to ACKNOWLEDGED
  -> Entry appears in the selected party's register
  -> Entry is assigned to the correct 15-day period


## 5.2 Owner-approved change flow

User opens an existing billing detail
  -> Submit change request (record, field, proposed value, reason)
  -> System records request and notifies owner
  -> Owner authenticates and reviews old/new values
  -> Owner approves or rejects
  -> If rejected: record decision; do not change billing data
  -> If approved: backend revalidates and applies authorized update
  -> Audit stores requester, approver, reason, timestamp, old/new values
  -> If an archived CSV is affected: preserve original and create a new version
  -> Notify requester and owner of outcome


## 5.3 CSV cycle export flow

Select month and period
  -> Resolve exact start/end dates
  -> Read a consistent snapshot of relevant committed transactions
  -> Validate totals and record count
  -> Generate UTF-8 CSV with cycle ID and export version
  -> Calculate SHA-256 file hash
  -> Encrypt file before storage or use storage-level encryption plus controlled key management
  -> Store in protected archive with restricted permissions
  -> Record file ID, cycle ID, version, hash, creator, timestamp, and row count
  -> Verify stored artifact
  -> Make available to authorized users


## 5.4 Billing period logic



| Transaction day | Period start | Period end |
| --- | --- | --- |
| 1–15 | First day of that month | 15th day of that month |
| 16–last day | 16th day of that month | Actual last calendar day of that month |


Use the configured business timezone. For database queries, use clear inclusive/exclusive date boundaries to avoid time-of-day edge cases. February ends on day 28 or 29 as appropriate.


# 6. UI/UX Design Brief


## 6.1 Design principles

- Make daily entry the primary and fastest workflow.
- Keep the visual language close to a familiar paper bill book, while improving readability.
- Use clear labels for Original Quantity, Reduction, Billable Quantity, Rate, and Amount.
- Use visible Customer/Dealer selection to prevent records being saved to the wrong register.
- Support keyboard navigation and mobile/tablet responsive layouts.
- Show clear save confirmation and permanent transaction ID.
- Use read-only detail views for committed entries and a Request Change action for existing billing details.
- Owner approval pages must clearly compare original and proposed values.

## 6.2 Required screens



| Screen | Key elements |
| --- | --- |
| Login | Username/email, password, MFA when enabled. |
| Dashboard | Today's entries, current period, quick actions, pending owner requests. |
| Daily Entry | Party type, autocomplete party, date, flower, quantity, rate, reduction preview, total, save. |
| Party management | Customer/dealer list, search, add form, archive status, detail/history. |
| Flower varieties | Search, add variety, unit, suggested current rate, active status. |
| Transaction History | Filters, paginated results, details, correction request. |
| Owner Change Queue | Pending requests, before/after values, reason, requester, approve/reject. |
| Billing Periods | Month, period, transaction count, totals, export status. |
| Dealer Print Center | Select specific dealer, filter date range/cycle, view unbilled/settled items, 1-click print (2 dealers per A4 sheet, duplex support). |
| Secure Archive | Cycle files, versions, hash/verification state, authorized download. |
| Audit & Settings | Audit search, roles, policy configuration, backup status. |



## 6.3 Daily entry wireframe (illustrative)

### Mode 1: Standard Daily Entry
```text
+--------------------------------------------------------------+
| NMS FLORA                                      Daily Entry   |
+--------------------------------------------------------------+
| Date: [24-10-2026] (Click to pick any past or current date)  |
| Party type: ( Customer ) ( Dealer )                          |
| Party: [Type first letters........................] [+ New]  |
| Flower: [Type variety................................] [+ New]|
| Original quantity: [50.000] [kg]   Rate per kg: [120.00]     |
| Reduction rule: [Whole 10-kg Block Policy]                   |
| Reduction: [5.000] kg   Billable quantity: [45.000] kg       |
| Payment: ( Cash ) ( Credit )    Status: [ PENDING ]          |
| Amount: ₹5,400.00                                            |
| [Save Transaction] [Clear Unsaved Form]                      |
+--------------------------------------------------------------+
| After save: Transaction ID + committed timestamp             |
+--------------------------------------------------------------+
```

### Mode 2: Customer Inward Lot & Multi-Dealer Split Allocation
```text
+-----------------------------------------------------------------------+
| NMS FLORA                 Customer Lot Inward & Split Allocation      |
+-----------------------------------------------------------------------+
| Date: [25-10-2026]                                                    |
| Customer (Farmer): [Lohith - Hosur...........................] [+ New]|
| Flower: [Small Rose (Red)....................................] [+ New]|
| Total Inward Qty: [ 55.000 kg ] (Bag entry: 30+25)                    |
| Gross Customer Reduction: [ 5.000 kg ]   Net Inward Qty: [ 50.000 kg ]|
+-----------------------------------------------------------------------+
| DEALER SALES ALLOCATIONS:                                             |
| # | Dealer Name         | Allocated | Less | Net Qty | Rate | Amount  |
| 1 | Vinod Marya         | 20.000 kg | 2 kg | 18 kg   | ₹120 | ₹2,160  |
| 2 | Lalit Hosur         | 25.000 kg | 2 kg | 23 kg   | ₹125 | ₹2,875  |
| 3 | Madhu Lalit         |  7.000 kg | 0 kg |  7 kg   | ₹110 |   ₹770  |
| 4 | [UNSOLD / BALANCE]  |  3.000 kg | 0 kg |  3 kg   |   ₹0 |     ₹0  |
+-----------------------------------------------------------------------+
| Allocated Total: 55.000 kg / 55.000 kg [BALANCE REMAINING: 0.000 kg]   |
| Customer Realization Total: ₹5,805.00 (No commission deducted)         |
| [ Commit Inward Lot & Auto-Bill Dealers ]                             |
+-----------------------------------------------------------------------+
* Unsold/leftover flower stock is recorded at Rate = ₹0 (Amount = ₹0) to account for 100% of inward weight.
* Commission is skipped; customer receives full net realization.
* Auto-creates Customer Ledger record (55 kg supplied, ₹6,025 realization)
* Auto-posts individual purchase bills to Vinod, Lalit, and Madhu registers!
```

### 6.3.1 Multi-Device Responsive Design Strategy
* **Laptop / Desktop (≥ 1024px)**:
  - High-density keyboard-centric layout for high-speed morning data entry.
  - Shortcut navigation: `Enter` moves to next cell, `Tab` selects autocomplete, `Ctrl+S` commits.
  - Multi-column side-by-side view (Customer lot on left, Dealer split allocations on right).
* **Tablet / iPad (768px – 1023px)**:
  - Optimized for counter touch operation in the mandi.
  - Touch-friendly keypad popups for fast quantity entry (`30+25`).
  - Large tap targets for Cash/Credit and Acknowledge buttons.
* **Mobile (Smartphones < 768px)**:
  - Vertical card-based layout with collapsible dealer allocation accordion.
  - Sticky bottom action bar (`Save & Print Slip`).
  - Native date picker and swipe gestures to acknowledge bills.


## 6.4 Confirmed Physical Print Formats & Mandi Workflow

### 6.4.1 Standard A4 Paper Strategy (2 Dealers per Sheet)
* **Paper Type**: Standard **A4 Plain Paper** (210 × 297 mm, 70–75 GSM).
* **2-Dealer Split Layout**: 
  - Each A4 sheet is split horizontally into **two equal half-sheet bills** (top half = Dealer 1, bottom half = Dealer 2).
  - Can be torn or cut in half, or handed as a dual slip.
  - Matches the physical dimensions of the traditional A5 / 1/6 Demy bill book (~148 × 210 mm).
* **Duplex / Backside Continuation**:
  - If a dealer's transactions exceed the half-sheet (more than 10–12 items), the bill prints **on the reverse/backside** (duplex continuation) to avoid wasting additional paper sheets.
* **Digital-First Daily Operation**:
  - Daily transactions are **not printed by default every morning**; they are logged digitally and prominently tracked on the live dashboard and registers.
  - Printing is performed **on-demand** when a specific dealer requests a bill, or during 15-day cycle settlements.

### 6.4.2 Specific Dealer Print Center
A dedicated section allowing operators to:
1. Select any specific dealer from autocomplete (e.g. `Vinod Marya`).
2. Filter by date range (e.g., today, yesterday, 1st–15th cycle, or custom dates).
3. Preview pending/unbilled transactions.
4. Click **Print Dealer Bill** (formats 2 dealers per A4 sheet with duplex continuation if lines exceed the page).

### 6.4.3 Header Elements (Preserved from Hosur Samples)
* Invocations: `|| Shree Lagumamma Devi Prasanna ||` • `|| Shree Pattalamma Devi Prasanna ||` • `|| Shree Shavari Amma Devi Krupa ||`
* Business Name: **NMS FLOWERS** (Flower Order Suppliers & Commission Agent)
* Address: `Arulmigu Kalikamba Kamateshwarar Flower Market, Near by GRT Jewellery, Hosur - 635 109`
* Contact Phones: `Cell : +91 99442 71913, +91 70101 02623`

### 6.4.4 Daily Register Ground-Truth Rules
1. **Commission Skipped**: No commission or dalali fee is deducted; customer realization = sum of dealer sales.
2. **Unsold Flowers at ₹0 Rate**: Leftover or spoiled quantities are recorded with `rate = 0` and `amount = 0`, ensuring inward weight equals allocated weight.
3. **Party Town/Location Identifier**: Distinguishes parties by location (`Lalit Hosur`, `Arun M. Halli`, `Sathish V.C.H`).
4. **Multi-Bag Weight Entry (`32+35`)**: Evaluates multi-bag expressions to auto-sum total weight.


# 7. Database Schema Blueprint

The following is a logical schema. Production migrations must add indexes, foreign keys, approval constraints, safe write functions, grants, and operational controls. Do not deploy the sample DDL without review.


## 7.1 Core entities



| Entity | Purpose | Mutability policy |
| --- | --- | --- |
| customers | Customer master | Controlled updates; archive instead of delete when referenced. |
| dealers | Dealer master | Controlled updates; archive instead of delete when referenced. |
| flower_varieties | Flower catalog | Controlled updates; preserve references. |
| price_history | Time-based rates | Append new price versions; don't rewrite historical transaction rates. |
| transactions | Transaction header | Append-only after commit. |
| transaction_lines | Flower quantity/rate calculation lines | Append-only after commit. |
| change_requests | Proposed edits to existing billing details | Status transitions audited; never silently erase requests. |
| audit_events | Security and business event trail | Append-only. |
| billing_periods | Period metadata | Controlled lifecycle. |
| csv_exports | CSV archive metadata and versioning | Append-only export versions. |
| integrity_checkpoints | External/periodic hashes | Append-only checkpoints. |
| backup_registry | Backup metadata and verification | Append-only operational history. |



## 7.2 Schema relationship rules

- Each transaction references exactly one customer or one dealer, never both.
- Each transaction line references one flower variety and stores a snapshot of the name/unit/rate needed for historical interpretation.
- Store original quantity, reduction quantity, billable quantity, rate, amount, and calculation policy version.
- Use NUMERIC/DECIMAL for quantities and money.
- Use UUID identifiers and database-generated unique transaction numbers.
- Use foreign keys and constraints; do not rely on frontend validation alone.
- A CSV export references a billing period and has a unique version identifier, storage key, file hash, row count, generation timestamp, and creator.
- Change requests identify the target record, field(s), proposed value, reason, requester, approver, status, and decision timestamps.

## 7.3 Sample PostgreSQL master tables

```sql
CREATE TABLE customers (
  customer_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_name TEXT NOT NULL,
  normalized_name TEXT NOT NULL,
  phone TEXT,
  address TEXT,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE dealers (
  dealer_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  dealer_name TEXT NOT NULL,
  normalized_name TEXT NOT NULL,
  phone TEXT,
  address TEXT,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE flower_varieties (
  flower_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  flower_name TEXT NOT NULL,
  normalized_name TEXT NOT NULL,
  unit TEXT NOT NULL DEFAULT 'kg',
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```


## 7.4 Transaction schema design requirements

```yaml
transactions:
  transaction_id UUID PRIMARY KEY
  transaction_number BIGINT UNIQUE GENERATED BY DATABASE
  transaction_date DATE NOT NULL
  party_type ENUM('CUSTOMER','DEALER') or CHECK-constrained TEXT
  customer_id nullable FK
  dealer_id nullable FK
  billing_period_id FK or validated start/end dates
  payment_type ENUM('CASH','CREDIT') NOT NULL DEFAULT 'CREDIT'
  bill_status ENUM('PENDING','ACKNOWLEDGED','BILLED','SETTLED','CANCELLED') NOT NULL DEFAULT 'PENDING'
  acknowledged_at TIMESTAMPTZ nullable
  acknowledged_by TEXT nullable
  settled_at TIMESTAMPTZ nullable
  created_by UUID NOT NULL
  created_at TIMESTAMPTZ NOT NULL
  record_hash TEXT
  previous_hash TEXT

transaction_lines:
  line_id UUID PRIMARY KEY
  transaction_id FK NOT NULL
  flower_id FK NOT NULL
  flower_name_snapshot TEXT NOT NULL
  unit_snapshot TEXT NOT NULL
  original_quantity NUMERIC(12,3) NOT NULL CHECK (> 0)
  rate_per_unit NUMERIC(12,2) NOT NULL CHECK (>= 0)
  reduction_quantity NUMERIC(12,3) NOT NULL CHECK (>= 0)
  billable_quantity NUMERIC(12,3) NOT NULL CHECK (>= 0)
  amount NUMERIC(14,2) NOT NULL CHECK (>= 0)
  calculation_policy_version TEXT NOT NULL

lot_allocations:
  allocation_id UUID PRIMARY KEY DEFAULT gen_random_uuid()
  inward_transaction_id UUID FK NOT NULL (References customer transaction)
  inward_line_id UUID FK NOT NULL (References transaction_lines)
  dealer_id UUID FK NOT NULL (References dealers)
  dealer_name_snapshot TEXT NOT NULL
  allocated_quantity NUMERIC(12,3) NOT NULL CHECK (> 0)
  dealer_reduction NUMERIC(12,3) NOT NULL DEFAULT 0 CHECK (>= 0)
  dealer_billable_qty NUMERIC(12,3) NOT NULL CHECK (> 0)
  rate_per_unit NUMERIC(12,2) NOT NULL CHECK (>= 0)
  amount NUMERIC(14,2) NOT NULL CHECK (>= 0)
  payment_type ENUM('CASH','CREDIT') NOT NULL DEFAULT 'CREDIT'
  bill_status ENUM('PENDING','ACKNOWLEDGED','BILLED','SETTLED') NOT NULL DEFAULT 'PENDING'
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
```

The schema above is intentionally a design blueprint rather than a complete executable migration. The final migration must enforce billable_quantity = original_quantity − reduction_quantity and validate the selected reduction policy in trusted database/backend logic.


## 7.5 Immutability and owner approvals

- Normal application role cannot UPDATE, DELETE, or TRUNCATE committed ledger tables.
- Ledger tables are owned by a separate NOLOGIN database owner role, not the application role.
- Triggers reject updates/deletes on committed ledger rows as a defense-in-depth control.
- Only approved, narrowly scoped write functions/services may create ledger records.
- Billing-detail edits must enter change_requests and be applied only after owner authorization.
- An owner approval must be checked by the backend and persisted; frontend button visibility is not security.
- Privileged database changes require separate credentials, monitoring, and independent recovery controls.

# 8. Owner Approval, Audit, and Archive Policy


## 8.1 Change permission matrix



| Action | Data-entry user | Owner |
| --- | --- | --- |
| Create new daily transaction | Allowed if role grants it | Allowed |
| Register new customer/dealer/flower | Allowed if role grants it | Allowed |
| Change existing billing detail | Submit request only | Approve/reject; authorized change applied after approval |
| Delete committed transaction | Not allowed | Not through normal UI; use correction/reversal workflow |
| Overwrite archived CSV | Not allowed | Not allowed; generate a new version |
| Download archive CSV | Permission-based | Allowed |
| Approve own sensitive change | Not applicable | Policy should require reauthentication; consider second approver for high-risk cases |



## 8.2 Required audit fields

- Event ID and timestamp.
- Actor/requester ID and role.
- Action and affected entity/record ID.
- Reason and request ID.
- Original value and proposed/new value for authorized changes.
- Approver ID and decision timestamp.
- Correlation/request ID and relevant security metadata, without logging passwords or secrets.
- Export file ID, version, hash, row count, and storage verification status where applicable.

## 8.3 Archive protection model

- Encrypt files at rest and use TLS in transit.
- Keep encryption keys separate from the archive and restrict key access.
- Do not expose storage credentials or direct unrestricted filesystem access to browser users.
- Use a dedicated service identity with write-new-object permission; avoid overwrite/delete permissions.
- Use object versioning and retention lock/WORM where supported and correctly configured.
- Maintain a separate off-site backup under independent credentials.
- A file hash detects change only when compared with a trusted hash/checkpoint; it does not itself prevent deletion.
- Encryption protects confidentiality; retention controls and backups protect against erasure and loss.

# 9. CSV Export Specification


## 9.1 Cycle naming

NMS_Flora_YYYY-MM_First_Half_v001.csv
NMS_Flora_YYYY-MM_Second_Half_v001.csv

Examples:
NMS_Flora_2026-10_First_Half_v001.csv
NMS_Flora_2026-10_Second_Half_v001.csv


## 9.2 Suggested CSV columns

- Cycle ID, export version, export timestamp.
- Transaction ID and transaction date.
- Party type and party ID/name snapshot.
- Payment type (Cash/Credit) and Bill Status (Pending, Acknowledged, Billed, Settled).
- Flower ID/name snapshot and unit.
- Original quantity, reduction quantity, billable quantity.
- Rate per unit, amount, calculation-policy version.
- Creator and transaction creation timestamp, where appropriate for the intended report.
Final column names and order must be adjusted to match the business owner's reporting needs and paper bill-book format. Keep machine-readable IDs in the archive even if they are not printed on the customer-facing paper bill.


## 9.3 Export version behavior

- Generate the first snapshot as version 001 for a billing period.
- Never replace an existing archive object with a later export.
- If an owner-approved change affects that period, create version 002 or the next version.
- Mark the latest approved export version as current in database metadata without removing prior versions.
- Preserve the reason, approval reference, source transaction IDs, file hash, row count, and generation time.
- Verify the uploaded/encrypted artifact and record the verification result.

# 10. Security, Backup, and Recovery


## 10.1 Minimum security controls

- Role-based access control and least privilege.
- Owner MFA and reauthentication for sensitive approvals.
- Secrets stored in a secret manager or protected deployment environment, never source code.
- TLS for application/database connections where applicable.
- Separate database ownership from application runtime identity.
- Restrict schema changes and monitor privileged DDL.
- Rate-limit and validate APIs; use CSRF protection where session-based authentication requires it.
- Log security events without recording passwords, tokens, or encryption keys.

## 10.2 Backup approach

- PostgreSQL base backups plus continuous WAL archiving for point-in-time recovery.
- Encrypted off-site backups with independent credentials.
- Retention-locked copies where available.
- Automated backup success/failure alerts.
- Daily integrity checks and periodic file-hash verification.
- Monthly restore test in an isolated environment.
- Document recovery procedures and test that database rows and archived files can be recovered together.


| Operational target | Initial target (validate during deployment) |
| --- | --- |
| Autocomplete response | Usually under 300 ms for typical searches |
| Save transaction | Usually under 1 second under normal load |
| Common history search | Usually under 2 seconds with indexes and pagination |
| Recovery Point Objective | 5 minutes or less, subject to WAL/backup configuration |
| Recovery Time Objective | 4 hours or less, subject to infrastructure and restore tests |



# 11. Testing and Acceptance Criteria



| Test ID | Test | Pass condition |
| --- | --- | --- |
| AT-01 | Create customer/dealer | Correct entity type is created and searchable. |
| AT-02 | Autocomplete | Suggestions appear for first-letter and partial-name search. |
| AT-03 | Create flower variety | New variety is searchable and selectable. |
| AT-04 | Quantity calculation | For 50 kg, ₹120/kg, and 5 kg reduction, amount is ₹5,400. |
| AT-05 | 10 kg block reduction rule | For 55 kg (or any 50–59 kg), reduction is exactly 5 kg with no decimal deduction (billable = 50 kg). |
| AT-06 | Party separation | Customer entries appear only in customer register; dealer entries in dealer register. |
| AT-07 | Period boundary | Days 1 and 15 map to first period; day 16 and month end map to second. |
| AT-08 | Ledger mutation | Normal application role cannot update/delete/truncate committed ledger records. |
| AT-09 | Owner approval | Existing billing detail remains unchanged until owner approval. |
| AT-10 | Audit | Request, approval/rejection, old/new values, reason, and timestamps are preserved. |
| AT-11 | CSV versioning | A new export never overwrites the prior export. |
| AT-12 | Archive access | Unauthorized users cannot list/download protected archive files. |
| AT-13 | Integrity | File and ledger verification detects a controlled test alteration. |
| AT-14 | Restore | Database and required archive artifacts can be restored in an isolated test. |
| AT-15 | Paper layout | Final printable report matches the supplied sample after layout approval. |



## 11.1 Release gates

- Do not deploy until the quantity-reduction rule is confirmed.
- Do not finalize printable layout until the current paper bill-book samples are reviewed.
- Do not enable production writes until permissions and mutation tests pass.
- Do not consider the archive safe until restore tests and access-control tests pass.
- Do not permit owner approval via frontend-only logic.

# 12. Implementation Roadmap



| Phase | Work | Deliverable / exit gate |
| --- | --- | --- |
| 0 | Paper workflow discovery and rule confirmation | Sample customer/dealer bill books reviewed; quantity rule confirmed. |
| 1 | Requirements and Figma wireframes | PRD, app flow, screen approval. |
| 2 | PostgreSQL schema and migrations | Master data, transaction model, constraints, roles. |
| 3 | Authentication and authorization | Owner/data-entry roles; secured API. |
| 4 | Party and flower management | Create/search forms and autocomplete. |
| 5 | Daily entry and calculation | Server-side calculation and committed transaction ID. |
| 6 | Owner change workflow | Request, notification, approval/rejection, audit. |
| 7 | Historical search and period grouping | Correct registers and 15-day period results. |
| 8 | CSV generation and encrypted archive | Versioned cycle exports and protected downloads. |
| 9 | Integrity, backups, monitoring | Verified backup and restore procedures. |
| 10 | End-to-end testing | Acceptance tests pass. |
| 11 | Pilot deployment | Owner validates against real paper records. |
| 12 | Production release | Monitoring, support and recovery runbook active. |



## 12.1 Suggested development order

- Confirm the real paper workflow and quantity-reduction edge cases.
- Build the database protections before building the daily-entry UI.
- Implement party/flower autocomplete and daily entry.
- Verify calculated totals against hand calculations.
- Implement owner-approved changes and immutable audit history.
- Implement 15-day grouping and CSV snapshots.
- Secure and verify the encrypted archive.
- Test restore, permissions, and period reconciliation.
- Only then move to production.

# 13. Open Decisions to Confirm Before Production

These are the only business questions that remain unresolved from the information currently provided. The system can be designed now, but these values must be confirmed before production.



| Question | Why it matters | Current status | Confirmed Decision |
| --- | --- | --- | --- |
| For 55 kg, is reduction 5 kg or 5.5 kg? | Defines calculation and historical consistency. | **CONFIRMED** | **5.0 kg reduction** (whole 10-kg blocks only, no decimal reduction; applies to all 50–59 kg: `reduction = floor(original_quantity / 10)`). For 55 kg, reduction is 5 kg and billable is 50 kg. |
| Can one saved entry contain multiple flower varieties, or is each flower a separate line? | Determines daily-entry form and transaction grouping. | **CONFIRMED** | **Yes**, a single daily entry supports multiple flower line items under one transaction. |
| Should each cycle CSV contain all parties in one file, or separate customer and dealer files plus a combined file? | Determines export output and archive naming. | **CONFIRMED** | **All three** (one master combined CSV with Party Type, plus separate dedicated customer and dealer CSV files). |
| Which fields are included in a billing-detail update, and can any user submit a request? | Defines permissions and approval UI. | **CONFIRMED** | Permitted data-entry users can submit proposed modifications; owner alone approves/rejects before changes apply. |
| Current customer and dealer paper-bill layout | Required for exact print reproduction. | **CONFIRMED** | **Standard A4 Paper** (2 dealer bills split per A4 sheet; duplex backside continuation if lines exceed). Includes on-demand **Specific Dealer Print Center**. |
| Is commission or dalali fee deducted? | Determines payout calculation. | **CONFIRMED** | **Skip commission**. Customer payout is the direct net realization from dealer sales. |
| How are unsold/leftover flowers handled? | Balances customer inward weight. | **CONFIRMED** | **Recorded at Rate = ₹0.00** (Amount = ₹0.00) so 100% of incoming weight is accounted for. |
| Who is the designated owner account and recovery contact? | Required for approval and account recovery. | Deployment phase | Configured during initial installation / deployment setup. |



# 14. Final Development Directive

Build NMS Flora as a secure modular web application that digitizes the existing daily flower transaction process. Every entry must be linked to a customer or dealer, preserve original quantity and rate, calculate reduction and amount using a confirmed versioned policy, and automatically appear in the correct register and 15-day cycle. Existing billing details can change only after owner approval. Committed ledger history must not be overwritten or deleted through normal application operations. Each billing-cycle CSV must be generated as a versioned snapshot, encrypted, access-controlled, integrity-checked, and preserved with independent backups. Exact paper-bill printing must follow the samples supplied by the owner.
