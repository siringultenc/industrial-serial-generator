# industrial-serial-generator
# Industrial Serial Number & As-Built Configuration Manager

[![Python Version](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Database](https://img.shields.io/badge/database-SQLite3-lightgrey.svg)](https://www.sqlite.org/)
[![Compliance](https://img.shields.io/badge/standard-AS9100%20%7C%20ISO%209001-green.svg)]()

A standalone desktop application designed for discrete manufacturing and systems engineering to manage hierarchical Bill of Materials (BOM), automated serial number generation, device ID pools, and full As-Built traceability. Built to satisfy traceability requirements for industrial equipment and defense-grade assembly operations (AS9100 / ISO 9001).

---

## Key Features

### 1. Dynamic Serial Number Engine
* **Token-Based Masking:** Configure complex serial formats using dynamic tokens:
  * `[SAYAC:N]`: Sequential numeric counter with configurable padding (e.g., `001`, `0001`).
  * `[HARF_SAYAC:N]`: Alphanumeric rollover counters (e.g., `A99` transitions automatically to `B01`).
  * `[VER]`: Hardware/software revision tracking.
  * `[YIL]` / `[YIL4]` / `[AY]`: System timestamp stamps.
  * `[ANA_SN]`: Automatic inheritance of parent serial numbers into sub-assemblies.

### 2. Multi-Level BOM & As-Built Treeview
* **Parent-Child Serialization:** Generates serial numbers for top-level assemblies (Level 0) and linked sub-components (Level 1) in a single batch.
* **Hierarchical Tree View:** Visual exploration of assemblies and their sub-units with live search, level filtering, and sorting.
* **Conflict & Collision Prevention:** Real-time database checks prevent duplicate serial number generation and redundant Device ID assignments.

### 3. Communication & Device ID Pooling
* **Linear & Stride Allocation:** Supports sequential single-step increments or stride-based block allocations per production set.
* **Independent Counter Tracking:** Manages dedicated pools for hardware communications (CAN-bus IDs, MAC offsets, device identifiers).

### 4. Data Safety & Audit Log
* **Pre-Action Automated Backups:** Creates timestamped SQLite database snapshots before deletion or bulk import events.
* **Soft Deletion & Archive:** Deleted items are archived to an audit log (`deleted_log`) with operator attribution and restore capabilities.
* **Integrity Guard:** Deletion of parent assemblies offers cascade management (re-linking orphaned sub-assemblies to root status).

### 5. Universal Data Interchange
* **Raw Excel / CSV Parsing:** Native OpenXML and CSV engine to import legacy production logs without external office suite dependencies.
* **Export Utilities:** One-click CSV export formatted for ERP/MES ingest and spreadsheet auditing.

---

## Architecture & Tech Stack

* **GUI Framework:** Python `tkinter` / `ttk` with Per-Monitor High-DPI v2 scaling.
* **Storage Layer:** Embedded `sqlite3` database engine with foreign-key cascade options and relative path management.
* **Image Processing:** `Pillow` (PIL) for product thumbnail rendering, clipboard capture (`Ctrl+V`), and modal inspection.
* **Drag-and-Drop:** `tkinterdnd2` integration for file ingestion.
* **File Processing:** Native `zipfile` and `xml.etree.ElementTree` parsing for zero-dependency spreadsheet processing.

---

## Directory Structure

```text
├── app.py                  # Main application script & UI logic
├── README.md               # Project documentation
├── .gitignore              # Ignores runtime databases and cache
└── data/                   # Auto-generated on first launch
    ├── serial_master.db    # SQLite database file
    ├── backups/            # Automated pre-action database backups
    └── product_images/     # Uploaded & pasted component visuals
Quick Start
Prerequisites
Python 3.8 or higher installed on your system.

Optional Dependencies
The application runs on standard Python libraries. For advanced image handling and drag-and-drop support:

Bash
pip install pillow tkinterdnd2 openpyxl
Running the Application
Clone the repository:

Bash
git clone [https://github.com/](https://github.com/)<siringultenc>/industrial-serial-manager.git
cd industrial-serial-manager
Launch the portal:

Bash
python app.py
Usage Guide
Configure ID Pools (Tab 4): Define hardware communication ID pools, rollover thresholds, and alphanumeric sequence parameters.

Setup BOM Templates (Tab 2): Define product codes, upload or paste schematic/product visuals (Ctrl+V), and configure sub-components with per-set quantities.

Run Production Batches (Tab 1): Select the target assembly, enter the Work Order (İş Emri) and batch quantity, then click Generate Batch to commit records.

Inspect Master Registry (Tab 3): Search, filter by hardware revision, modify attributes via right-click context menu, or export traceability trees to CSV.

License
Distributed under the MIT License. See LICENSE for more information.
