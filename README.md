# NMS Flora

> **Flower Transaction and Billing-Record Management System**  
> Digitizing handwritten daily customer and dealer bill books while preserving owner-controlled changes and protected billing-cycle archives.

---

## 📌 Master Project Specification
The comprehensive, production-ready specification has been compiled and is maintained directly in this repository:
- **Markdown Specification**: [`PROJECT_SPECIFICATION.md`](PROJECT_SPECIFICATION.md)
- **Original Word Document**: [`NMS_Flora_Complete_Development_Specification.docx`](NMS_Flora_Complete_Development_Specification.docx)

---

## 🌸 Business Workflow & Confirmed Rules

1. **First-Letter Autocomplete for Dealers**:
   - Typing just the first letter (e.g. `V` for Vinod, `L` for Lalit, `M` for Madhu Lalit) instantly reveals matching dealers in a drop-down list. Pressing `Enter` or clicking selects the dealer immediately.
2. **Multi-Variety Dealer Lock Mode**:
   - Once a dealer is selected and the first variety is added, the **dealer name and serial number remain locked**.
   - The operator records all varieties for that dealer in rapid sequence: Variety $\rightarrow$ Quantity $\rightarrow$ Rate $\rightarrow$ Add Line.
   - When all varieties for that dealer are done, clicking **"Next Dealer"** (or pressing `Alt+N`) unlocks the form, advances the serial number, and focuses on the dealer input for the next buyer.
3. **Flower Varieties & Printed Short Letter Code**:
   - Each flower variety has an official **print letter / abbreviation** (e.g. `W` for Button White, `Y` for Button Yellow, `K` for Kakada, `AR` for Arali Red, `R` for Rose, `M` for Marigold).
   - In on-screen lists, both the full name and code badge appear.
   - On the **printed bills and paper slips**, only the **specific letter / short code** prints in the item column, matching Hosur market paper bill standards.
4. **Automated Calculations (Quantity, Less, Net, Amount)**:
   - Supports bag weight expressions (e.g. `32+35`).
   - Automatically computes:
     - Gross Quantity (kg)
     - Lessed Quantity: `floor(Gross / 10)` (whole 10-kg block reduction)
     - Net Billable Quantity: `Gross - Less`
     - Total Amount: `Net Qty * Rate`
5. **Automatic Current Date**:
   - System date always defaults to the current local date automatically upon opening.
6. **Save Daily Record & Separated Dealer Sections**:
   - When morning sales are completed, the operator clicks **"💾 Save & Finalize Day's Record"**.
   - All entries for the date are automatically split and grouped into **Separated Dealer Sections/Cards**:
     - Each dealer gets an individual card with their serial number, all flower varieties bought, gross weight, less, net weight, and total amount.
     - Individual slips can be previewed or printed on-demand.
7. **Owner Authentication & Dealer Reassignment**:
   - Once saved, daily records require **Owner Authentication**:
     - Status transitions from `SAVED` to `AUTHENTICATED` upon Owner verification.
     - Records are locked against casual tampering.
   - **Flower Reassignment**: If another dealer takes the flower lot, the Owner can reassign the transaction line to the correct dealer with an audit log.
8. **Standard A4 Dual-Slip Printing**:
   - 2 dealer bills per standard A4 sheet with duplex continuation on reverse side if lines exceed half a page.
9. **15-Day Cycle CSV Archives**:
   - Generates SHA-256 tamper-proof CSV snapshots for 1st–15th and 16th–month-end cycles.
10. **Multi-Device Responsive Experience**:
   - Optimized for laptop (rapid keyboard entry with `Enter` and `Alt+N`), tablet counter touch, and mobile screens.
   - **Mobile**: Responsive card view with quick-action buttons.

---

## 🏗️ Architecture & Technology Stack

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Frontend** | React + TypeScript + Vite | High-performance, responsive operator & owner interface |
| **Styling** | Vanilla CSS / Tailored Design System | Clean, high-contrast, paper-bill inspired UI |
| **Backend** | Java 21 / Spring Boot or Node / Python Service | Financial decimal arithmetic, idempotency, role-based security |
| **Database** | PostgreSQL | Foreign keys, check constraints, append-only triggers |
| **Archival & Backup** | Encrypted Object Storage + WAL | Versioned snapshots & offsite disaster recovery |

---

## 🖨️ Printing & Paper Strategy

1. **Standard A4 Paper (Universal & Economical)**:
   - Prints on standard **A4 paper** (no need to buy custom-cut sizes).
   - **2 Dealers per A4 Sheet**: Each A4 page is split horizontally into two half-sheet bills (Top = Dealer 1, Bottom = Dealer 2).
   - **Duplex / Backside Continuation**: If a dealer's entries exceed the half-page, it continues printing on the backside (duplex) to avoid wasting sheets.
2. **Specific Dealer Print Center**:
   - Operators can select any specific dealer from autocomplete, filter by date range/cycle, preview items, and print on-demand.
3. **Digital-First Daily Workflow**:
   - Daily transactions are not printed automatically every morning; they are logged digitally and monitored live on screen. Printing is on-demand when dealers request statements or during 15-day settlement.
4. **Printer Compatibility**:
   - Any standard A4 printer (e.g., **Epson EcoTank L3210/L3250**, **Brother DCP-T520W**, or monochrome laser) handles standard A4 paper at the lowest running cost.
