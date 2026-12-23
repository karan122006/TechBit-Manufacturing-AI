"""
Generate TechBit Manufacturing AI Finance Operations Platform — Specification Sheet (.docx)
"""
from docx import Document
from docx.shared import Pt, Inches, RGBColor, Twips
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

# Colors
DARK_BLUE = RGBColor(0x1F, 0x38, 0x64)
MED_BLUE = RGBColor(0x2E, 0x53, 0x95)
LIGHT_BLUE = RGBColor(0x44, 0x72, 0xC4)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
BLACK = RGBColor(0x00, 0x00, 0x00)

doc = Document()

# Set base style
style = doc.styles['Normal']
style.font.name = 'Calibri'
style.font.size = Pt(11)
style.font.color.rgb = BLACK

# Set margins
for section in doc.sections:
    section.top_margin = Inches(0.75)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.75)
    section.right_margin = Inches(0.75)


def add_heading(text, level=1):
    """Add a heading with custom formatting."""
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.color.rgb = DARK_BLUE if level == 1 else MED_BLUE if level == 2 else LIGHT_BLUE
        run.font.name = 'Calibri'
    return h


def add_body(text, align='justify', space_after=6):
    """Add a body paragraph."""
    p = doc.add_paragraph()
    if align == 'justify':
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    elif align == 'center':
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif align == 'left':
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = p.add_run(text)
    run.font.size = Pt(11)
    p.paragraph_format.space_after = Pt(space_after)
    return p


def add_bullet(text, level=0):
    """Add a bullet point."""
    p = doc.add_paragraph(style='List Bullet' if level == 0 else 'List Bullet 2')
    run = p.add_run(text)
    run.font.size = Pt(11)
    p.paragraph_format.space_after = Pt(3)
    return p


def add_table(headers, rows, widths_inches=None, header_fill='1F3864'):
    """Add a formatted table."""
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = 'Table Grid'
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    # Header row
    hdr_cells = table.rows[0].cells
    for i, h in enumerate(headers):
        hdr_cells[i].text = h
        # Format header cell
        for paragraph in hdr_cells[i].paragraphs:
            for run in paragraph.runs:
                run.font.bold = True
                run.font.color.rgb = WHITE
                run.font.size = Pt(10)
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        # Shading
        tcPr = hdr_cells[i]._tc.get_or_add_tcPr()
        shd = OxmlElement('w:shd')
        shd.set(qn('w:val'), 'clear')
        shd.set(qn('w:fill'), header_fill)
        tcPr.append(shd)

    # Data rows
    for row in rows:
        cells = table.add_row().cells
        for i, val in enumerate(row):
            cells[i].text = str(val)
            for paragraph in cells[i].paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(10)
                    run.font.color.rgb = BLACK
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT

    # Set column widths
    if widths_inches:
        for i, width in enumerate(widths_inches):
            for row in table.rows:
                row.cells[i].width = Inches(width)

    return table


def add_page_break():
    """Add a page break."""
    doc.add_page_break()


def add_caption(text):
    """Add a centered italic caption."""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(text)
    run.font.size = Pt(10)
    run.font.bold = True
    run.font.italic = True
    run.font.color.rgb = DARK_BLUE
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(12)


# ============================================================================
# TITLE PAGE
# ============================================================================

# Title
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = title.add_run('TechBit Manufacturing AI')
run.font.size = Pt(40)
run.font.bold = True
run.font.color.rgb = DARK_BLUE

title2 = doc.add_paragraph()
title2.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = title2.add_run('Finance Operations Platform')
run.font.size = Pt(40)
run.font.bold = True
run.font.color.rgb = DARK_BLUE

subtitle = doc.add_paragraph()
subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = subtitle.add_run('Product Specification & Architecture Plan')
run.font.size = Pt(20)
run.font.color.rgb = MED_BLUE

subtitle2 = doc.add_paragraph()
subtitle2.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = subtitle2.add_run('MVP — Phase 1 Vertical Slice: Manufacturing Invoice-to-Payment')
run.font.size = Pt(14)
run.font.color.rgb = MED_BLUE

# Spacer
doc.add_paragraph()
doc.add_paragraph()

info = doc.add_paragraph()
info.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = info.add_run('Prepared for: TechBit Manufacturing AI — Small & Medium Manufacturing Businesses')
run.font.size = Pt(11)

info2 = doc.add_paragraph()
info2.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = info2.add_run('Prepared by: Senior Staff Software Engineer / AI Systems Architect')
run.font.size = Pt(11)

info3 = doc.add_paragraph()
info3.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = info3.add_run('Date: December 2026  |  Status: Draft for Review  |  Version: 1.0')
run.font.size = Pt(11)

# Spacer
doc.add_paragraph()
doc.add_paragraph()

# Document control table
add_heading('Document Control', 2)

control_data = [
    ['Document Title', 'TechBit Manufacturing AI Finance Operations Platform — Specification Sheet'],
    ['Document Type', 'Product Specification & Architecture Plan'],
    ['Version', '1.0 (Draft for Review)'],
    ['Status', 'Not yet approved for build'],
    ['Workspace', 'C:\\Users\\karan\\Desktop\\TechBit-Manufacturing-AI'],
    ['Reference Repositories',
     'https://github.com/alihdrndm/ledgic (MIT)  |  https://github.com/mshojaei77/invoice-to-pay-agent (MIT)'],
    ['Target Hardware', 'Intel i3 8th gen, 4 GB RAM (upgradable to 8 GB), Windows'],
    ['Max Disk Footprint', '8 GB (scaled application)'],
    ['Database', 'SQLite (local, zero-config), optional PostgreSQL migration'],
    ['Backend', 'Python 3.11+, FastAPI, SQLAlchemy, Pydantic v2'],
    ['Frontend', 'React + Vite + TypeScript, Tailwind CSS'],
    ['Build Mode', 'Specification only — no code built yet. Confirmation required before build.'],
]
add_table(['Field', 'Value'], control_data, widths_inches=[1.8, 5.2])

add_page_break()

# ============================================================================
# TABLE OF CONTENTS
# ============================================================================

add_heading('Table of Contents', 1)

toc_items = [
    '1. Executive Summary',
    '2. Product Vision & Core Value Proposition',
    '3. Target Customers & Market Assumptions',
    '4. Core Product Modules (A–J)',
    '5. Technical Architecture',
    '6. Database Schema Design',
    '7. API Design',
    '8. AI Architecture & Guardrails',
    '9. Manufacturing Business Rules Engine',
    '10. Security & Reliability Model',
    '11. First Vertical Slice: RM10,000 Manufacturing Scenario',
    '12. Implementation Phases',
    '13. Testing Strategy (30+ Synthetic Scenarios)',
    '14. Hardware Requirements & Resource Constraints',
    '15. Deployment & Operations',
    '16. Risk Management & Mitigations',
    '17. Reference Repository Comparison & Attribution',
    '18. Open Decisions & Assumptions',
    '19. Approval & Build Authorization',
]
for item in toc_items:
    add_body(item, align='left')

add_page_break()

# ============================================================================
# 1. EXECUTIVE SUMMARY
# ============================================================================

add_heading('1. Executive Summary', 1)

add_body(
    'TechBit is an AI-powered Manufacturing Finance Operations Platform designed for small and medium-sized '
    'manufacturing businesses (SMEs) that currently manage invoices, purchase orders, supplier payments, '
    'goods receipts, and customer payments through Excel, email, WhatsApp, and disconnected accounting software. '
    'The platform acts as an intelligent finance operations assistant that automates document intake, extraction, '
    'matching, exception management, approval workflows, and payment tracking.'
)

add_body(
    'Guiding principle: AI handles document understanding. Deterministic software handles financial decisions. '
    'Humans handle genuine exceptions. The LLM never approves payments, modifies balances, changes supplier bank '
    'details, overrides matching tolerances, releases fraud holds, or bypasses approval hierarchy.'
)

add_body(
    'This specification covers Phase 1 (MVP): a complete vertical slice from company setup through invoice upload, '
    'matching, exception creation, human review, and audit logging — using the manufacturing scenario of a RM10,000 '
    'PO with partial delivery and quality rejection.'
)

summary_data = [
    ['Product', 'TechBit Manufacturing AI Finance Operations Platform'],
    ['Target Users', 'Factory owners, finance managers, accounts/admin employees (1–5 per customer)'],
    ['Core Problem', 'Disconnected AP/AR processes across Excel, email, WhatsApp, and accounting software'],
    ['Primary Value', 'Automated invoice extraction, PO/GRN/invoice matching, exception routing, approval workflow, audit trail'],
    ['Key Differentiator', 'Manufacturing-specific four-way matching (PO + GRN + Quality Inspection + Invoice), UOM conversions, cumulative PO tracking'],
    ['AI Role', 'Optional enhancement for extraction, classification, and explanations. Never makes financial decisions.'],
    ['Financial Logic', '100% deterministic Python, Decimal arithmetic, unit-tested'],
    ['Hardware Target', 'i3 8th gen, 4 GB RAM, Windows, no Docker, max 8 GB disk footprint'],
]
add_table(['Attribute', 'Specification'], summary_data, widths_inches=[1.8, 5.2])

add_page_break()

# ============================================================================
# 2. PRODUCT VISION
# ============================================================================

add_heading('2. Product Vision & Core Value Proposition', 1)

add_body(
    'A manufacturer should be able to upload or forward invoices and supporting documents, and the application '
    'should automatically:'
)
vision_items = [
    'Read and extract invoice information from PDFs, images, and scanned documents',
    'Identify the supplier and corresponding purchase order',
    'Find the relevant goods receipt notes (GRNs)',
    'Match quantities, prices, taxes, and totals across PO, GRN, quality inspection, and invoice',
    'Identify discrepancies, duplicates, and suspicious transactions',
    'Recommend the appropriate action with supporting evidence',
    'Route only exceptional cases to a human',
    'Track invoice approval and payment status',
    'Generate reports and operational insights',
]
for item in vision_items:
    add_bullet(item)

add_body(
    'The product must be easy to adopt without requiring the factory to overhaul its entire accounting system. '
    'Excel imports and exports are first-class features. No actual bank transfers are executed in the MVP.'
)

add_page_break()

# ============================================================================
# 3. TARGET CUSTOMERS
# ============================================================================

add_heading('3. Target Customers & Market Assumptions', 1)

add_body('Primary segments:')
segments = [
    'Small manufacturing factories (5–100 employees)',
    'Component manufacturers',
    'Automotive parts manufacturers',
    'Electronics manufacturers',
    'Metal fabrication businesses',
    'Plastic injection moulding companies',
    'Industrial suppliers and distributors',
    'Contract manufacturing businesses',
]
for s in segments:
    add_bullet(s)

add_body('Customer profile:')
customer_data = [
    ['Employees', '5–100'],
    ['Accounts/admin staff', '1–5'],
    ['Invoices per year', 'Hundreds to thousands'],
    ['IT infrastructure', 'Limited'],
    ['AI/data engineering team', 'None'],
    ['Existing systems', 'Accounting software or Excel-based bookkeeping'],
    ['Willingness to change processes', 'Limited — product must integrate without ERP replacement'],
]
add_table(['Attribute', 'Assumption'], customer_data, widths_inches=[1.8, 5.2])

add_page_break()

# ============================================================================
# 4. CORE MODULES
# ============================================================================

add_heading('4. Core Product Modules (A–J)', 1)

add_body(
    'The platform comprises ten modules. Phase 1 implements Modules A–F (invoice automation core). '
    'Modules G–J are Phase 2+ additions.'
)

modules = [
    ('Module A — Smart Invoice Intake',
     'Accepts PDF uploads, images, scanned documents, multiple uploads, email attachments, mobile camera uploads, '
     'Excel/CSV imports. Auto-identifies document types (supplier invoice, tax invoice, credit note, debit note, '
     'PO, GRN, delivery order, packing list, supplier statement, payment receipt, customer invoice). Extracts '
     'structured fields with confidence score, source document reference, page number, bounding box, and validation '
     'status. Low-confidence fields enter an extraction review queue.'),
    ('Module B — Manufacturing Purchase Order Management',
     'Create and import POs, supplier assignment, item-level PO records, agreed unit prices, ordered quantities, '
     'delivery dates, payment terms, outstanding PO balances, multiple deliveries against one PO, multiple invoices '
     'against one PO, partial fulfilment tracking, closed/open/overdue POs. Manufacturing-specific: UOM support '
     '(pieces, kg, tonnes, metres, litres, boxes), configurable UOM conversions, blanket POs, split deliveries, '
     'cumulative quantities received/invoiced, remaining PO commitments, subcontracting support.'),
    ('Module C — Goods Receipt and Delivery Tracking',
     'Upload delivery orders and GRNs, manually record received quantities, link GRNs to POs, record partial '
     'deliveries, record damaged/rejected quantities, track pending inspections, record warehouse and delivery '
     'references, track accepted/rejected/pending quantities. Four-way matching: PO vs GRN vs Quality Inspection '
     'vs Invoice. Received quantity does not equal accepted quantity.'),
    ('Module D — AI Invoice Matching Engine (Core)',
     'Deterministic matching engine comparing invoices against POs, receipts, and contracts. Matching dimensions: '
     'supplier identity, PO reference, invoice reference, product/SKU, item description, quantity, UOM, unit price, '
     'tax, freight, discounts, total amount, currency, delivery references. Handles partial deliveries, partial '
     'invoices, multiple invoices vs one PO, multiple POs vs one invoice, price/quantity discrepancies, duplicates, '
     'missing GRNs, unmatched items, UOM conversion differences, credit notes, retrospective PO creation, contract '
     'price deviations. Configurable tolerances. All monetary calculations use Python Decimal — never float.'),
    ('Module E — Exception Management',
     'Centralized exception dashboard. Categories: price mismatch, quantity mismatch, duplicate invoice, missing PO, '
     'missing GRN, failed quality inspection, unknown supplier, incorrect tax, suspicious bank detail changes, '
     'extraction uncertainty, overdue invoice, contract deviation. Each exception: problem description, financial '
     'impact, relevant documents, expected vs actual values, recommended resolution, assigned employee, status, '
     'deadline, activity history. One-click actions: approve, reject, request clarification, hold payment, accept '
     'partial invoice, escalate, reassign. Human approval mandatory for high-risk transactions.'),
    ('Module F — Accounts Payable Automation',
     'Complete supplier invoice lifecycle with statuses: Received, Processing, Extraction Review, Matching, '
     'Exception, Awaiting Approval, Approved, Scheduled for Payment, Partially Paid, Paid, Rejected, Overdue. '
     'Supplier invoice register, due-date tracking, payment terms, outstanding balances, upcoming payment obligations, '
     'reminders, payment history, credit notes, supplier statement reconciliation, exportable payment reports, '
     'payment calendar. No actual bank transfers in MVP.'),
    ('Module G — Accounts Receivable',
     'Customer invoice register, payment tracking, outstanding receivables, overdue alerts, credit note tracking, '
     'partial payments, customer statements, reminder drafts (email/WhatsApp, requires user approval before sending), '
     'customer-wise outstanding balances.'),
    ('Module H — Supplier Intelligence',
     'Supplier database with contact info, historical prices, payment terms, purchase history, delivery performance, '
     'price fluctuations, rejected deliveries, invoice discrepancies, outstanding balances, bank details and change '
     'history. Insights: overcharging suppliers, delivery discrepancies, invoice errors, price increases, delayed '
     'deliveries. Evidence-based — no fraud labeling based solely on statistical anomalies.'),
    ('Module I — AI Finance Copilot',
     'Read-only AI assistant answering operational questions using company records. Permission-controlled tools and '
     'retrieval. Every answer references underlying records. Never fabricates transactions. Read-only by default — '
     'any record change requires explicit authorization.'),
    ('Module J — Owner\'s Dashboard',
     'Executive dashboard: total AP, total AR, invoices awaiting approval, invoices with discrepancies, overdue '
     'payments, upcoming obligations, outstanding collections, PO commitments, unmatched invoices, processing time '
     'saved, auto-processing percentage, first-pass matching rate. Charts: monthly invoice volume, supplier spending, '
     'outstanding liabilities, payment trends, exception categories, AR ageing.'),
]
for name, desc in modules:
    add_heading(name, 2)
    add_body(desc)

add_page_break()

# ============================================================================
# 5. TECHNICAL ARCHITECTURE
# ============================================================================

add_heading('5. Technical Architecture', 1)

add_body(
    'Architecture designed for i3 8th gen, 4 GB RAM, Windows, no Docker, no heavy infrastructure. SQLite database, '
    'lightweight Python backend, React frontend. All components run locally.'
)

arch_data = [
    ['Backend', 'Python 3.11+, FastAPI', 'Lightweight, async, mature ecosystem, low memory footprint'],
    ['ORM', 'SQLAlchemy 2.0', 'Mature, supports SQLite → PostgreSQL migration without domain logic changes'],
    ['Validation', 'Pydantic v2', 'Strict schemas, Decimal support, runtime validation'],
    ['Database', 'SQLite (single file)', 'Zero-config, no background service, persists to disk, no Docker required'],
    ['Frontend', 'React + Vite + TypeScript', 'Fast dev server, light build, professional B2B UI'],
    ['Styling', 'Tailwind CSS', 'Utility-first, no component library bloat'],
    ['Search', 'SQLite FTS5', 'Built-in full-text search, no separate service'],
    ['File Storage', 'Local filesystem + SHA-256 dedup', 'No cloud storage dependency, duplicate detection via hash'],
    ['Money Math', 'Python Decimal', 'Exact arithmetic, no float errors, unit-testable'],
    ['Workflow', 'SQLite-backed state machine', 'Persisted stages, claim/resume pattern, survives restarts'],
    ['Auth', 'Session-based (SQLite)', 'Lightweight; Supabase Auth optional later'],
    ['OCR/AI', 'Pluggable provider interface', 'Local OCR optional, cloud AI optional, manual entry always works'],
    ['Testing', 'pytest', 'Standard, lightweight, comprehensive coverage'],
]
add_table(['Layer', 'Technology', 'Rationale'], arch_data, widths_inches=[1.3, 2.2, 3.5])

add_body('Layer separation:', align='left')
layers = [
    'Frontend (React + Vite + TypeScript) → REST API (JSON)',
    'API Layer (FastAPI) → Authentication & RBAC, Organization isolation, Request validation',
    'Domain Layer (pure Python) → Money (Decimal), Matching engine, Duplicate detection, Business rules, Audit log',
    'Persistence Layer (SQLAlchemy + SQLite) → Organization-scoped tables, State machine, Hash-chained audit',
    'AI/OCI Layer (pluggable, optional) → Document classification, Structured extraction, Exception explanation, Finance copilot (read-only)',
]
for layer in layers:
    add_bullet(layer)

add_page_break()

# ============================================================================
# 6. DATABASE SCHEMA
# ============================================================================

add_heading('6. Database Schema Design', 1)

add_body(
    'All tables are organization-scoped via org_id. Multi-tenant data isolation is enforced in the service layer, '
    'not the frontend. SQLite for MVP with documented migration path to PostgreSQL.'
)

add_heading('6.1 Core Tables', 2)

schema_tables = [
    ('orgs — Tenants/Companies',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key, default gen_random_uuid()'],
         ['slug', 'TEXT', 'Unique, not null'],
         ['name', 'TEXT', 'Not null'],
         ['timezone', 'TEXT', 'Default UTC'],
         ['created_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('users — Employees',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['email', 'TEXT', 'Unique, not null'],
         ['full_name', 'TEXT', 'Not null'],
         ['role', 'TEXT', 'viewer | clerk | manager | controller | admin'],
         ['created_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('org_memberships — User → Org → Role',
     ['Column', 'Type', 'Constraints'],
     [
         ['org_id', 'UUID', 'FK → orgs'],
         ['user_id', 'UUID', 'FK → users'],
         ['role', 'TEXT', 'Not null'],
         ['created_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('suppliers — Supplier Master',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['display_name', 'TEXT', 'Not null'],
         ['legal_name', 'TEXT', ''],
         ['tax_id', 'TEXT', ''],
         ['tax_id_hash', 'TEXT', 'Hashed for privacy'],
         ['contact_email', 'TEXT', ''],
         ['bank_fingerprint', 'TEXT', 'Hash of bank details'],
         ['bank_last4', 'TEXT', 'Last 4 digits only'],
         ['w9_on_file', 'BOOLEAN', 'Default false'],
         ['created_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('supplier_bank_history — Bank Detail Change Audit',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['supplier_id', 'UUID', 'FK → suppliers'],
         ['changed_by', 'UUID', 'FK → users'],
         ['changed_at', 'TIMESTAMP', 'Default now()'],
         ['previous_fingerprint', 'TEXT', ''],
         ['new_fingerprint', 'TEXT', ''],
         ['verification_status', 'TEXT', 'pending | verified | rejected'],
     ]),
    ('purchase_orders — PO Header',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['po_number', 'TEXT', 'Unique per org, not null'],
         ['supplier_id', 'UUID', 'FK → suppliers, not null'],
         ['status', 'TEXT', 'open | closed | overdue | blanket'],
         ['ordered_at', 'DATE', 'Not null'],
         ['delivery_date', 'DATE', ''],
         ['payment_terms', 'TEXT', ''],
         ['currency', 'CHAR(3)', 'Default MYR'],
         ['total_amount', 'DECIMAL(12,2)', 'Not null'],
         ['is_blanket', 'BOOLEAN', 'Default false'],
     ]),
    ('po_lines — PO Line Items',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['po_id', 'UUID', 'FK → purchase_orders, not null'],
         ['line_no', 'INTEGER', 'Not null'],
         ['item_id', 'UUID', 'FK → items'],
         ['description', 'TEXT', 'Not null'],
         ['sku', 'TEXT', ''],
         ['qty_ordered', 'DECIMAL(12,3)', 'Not null'],
         ['uom', 'TEXT', 'pieces | kg | tonnes | metres | litres | boxes | other'],
         ['unit_price', 'DECIMAL(12,4)', 'Not null'],
         ['amount', 'DECIMAL(12,2)', 'Not null'],
         ['qty_received_cumulative', 'DECIMAL(12,3)', 'Default 0'],
         ['qty_invoiced_cumulative', 'DECIMAL(12,3)', 'Default 0'],
         ['qty_accepted_cumulative', 'DECIMAL(12,3)', 'Default 0'],
         ['qty_rejected_cumulative', 'DECIMAL(12,3)', 'Default 0'],
     ]),
    ('goods_receipts — GRN Header',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['po_id', 'UUID', 'FK → purchase_orders, not null'],
         ['grn_number', 'TEXT', 'Unique per org, not null'],
         ['received_at', 'TIMESTAMP', 'Not null'],
         ['received_by', 'UUID', 'FK → users'],
         ['delivery_reference', 'TEXT', ''],
         ['warehouse_reference', 'TEXT', ''],
         ['source', 'TEXT', 'upload | manual | email'],
     ]),
    ('grn_lines — GRN Line Items',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['grn_id', 'UUID', 'FK → goods_receipts, not null'],
         ['po_line_id', 'UUID', 'FK → po_lines, not null'],
         ['qty_received', 'DECIMAL(12,3)', 'Not null'],
         ['uom', 'TEXT', 'Not null'],
     ]),
    ('quality_inspections — Quality Results per GRN Line',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['grn_line_id', 'UUID', 'FK → grn_lines, not null'],
         ['qty_accepted', 'DECIMAL(12,3)', 'Default 0'],
         ['qty_rejected', 'DECIMAL(12,3)', 'Default 0'],
         ['qty_pending', 'DECIMAL(12,3)', 'Default 0'],
         ['inspection_date', 'DATE', ''],
         ['inspected_by', 'UUID', 'FK → users'],
         ['notes', 'TEXT', ''],
     ]),
    ('invoices — Supplier Invoice Header',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['document_id', 'UUID', 'FK → documents, not null'],
         ['supplier_id', 'UUID', 'FK → suppliers'],
         ['po_id', 'UUID', 'FK → purchase_orders'],
         ['invoice_number', 'TEXT', 'Not null'],
         ['invoice_number_norm', 'TEXT', 'Generated: uppercase alphanumeric only'],
         ['invoice_date', 'DATE', ''],
         ['due_date', 'DATE', ''],
         ['currency', 'CHAR(3)', 'Default MYR'],
         ['subtotal', 'DECIMAL(12,2)', ''],
         ['tax', 'DECIMAL(12,2)', 'Default 0'],
         ['freight', 'DECIMAL(12,2)', 'Default 0'],
         ['total', 'DECIMAL(12,2)', ''],
         ['status', 'TEXT', 'received | processing | extraction_review | matching | exception | awaiting_approval | approved | scheduled_for_payment | partially_paid | paid | rejected | overdue'],
         ['doc_confidence', 'DECIMAL(4,3)', ''],
         ['gate_passed', 'BOOLEAN', 'Default false'],
         ['duplicate_of', 'UUID', 'FK → invoices, set null'],
         ['touchless', 'BOOLEAN', 'Default false'],
         ['human_touches', 'INTEGER', 'Default 0'],
         ['received_at', 'TIMESTAMP', 'Not null'],
         ['posted_at', 'TIMESTAMP', ''],
         ['created_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('invoice_lines — Invoice Line Items',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['invoice_id', 'UUID', 'FK → invoices, not null'],
         ['line_no', 'INTEGER', 'Not null'],
         ['description', 'TEXT', 'Not null'],
         ['sku', 'TEXT', ''],
         ['item_id', 'UUID', 'FK → items'],
         ['qty', 'DECIMAL(12,3)', ''],
         ['uom', 'TEXT', ''],
         ['unit_price', 'DECIMAL(12,4)', ''],
         ['amount', 'DECIMAL(12,2)', ''],
         ['confidences', 'JSONB', 'Per-field confidence scores'],
         ['bboxes', 'JSONB', 'Bounding boxes when available'],
         ['po_line_id', 'UUID', 'FK → po_lines, set null'],
         ['gl_account_id', 'UUID', 'FK → gl_accounts, set null'],
     ]),
    ('invoice_fields — Per-Field Extraction Metadata',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['invoice_id', 'UUID', 'FK → invoices, not null'],
         ['field', 'TEXT', 'Not null'],
         ['value', 'TEXT', ''],
         ['confidence', 'DECIMAL(4,3)', 'Not null'],
         ['raw_confidence', 'DECIMAL(4,3)', ''],
         ['bbox', 'JSONB', 'Page + bounding box when available'],
         ['source', 'TEXT', 'llm | ocr | edi | human | rule'],
         ['version', 'INTEGER', 'Default 1'],
         ['set_by', 'UUID', 'FK → users, set null'],
         ['set_at', 'TIMESTAMP', 'Default now()'],
         ['validation_status', 'TEXT', 'pending | validated | corrected | rejected'],
     ]),
    ('documents — Uploaded Files',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['channel', 'TEXT', 'upload | email | photo | portal | edi'],
         ['storage_path', 'TEXT', 'Not null'],
         ['sha256', 'TEXT', 'Not null, unique per org'],
         ['mime', 'TEXT', 'Not null'],
         ['page_count', 'INTEGER', ''],
         ['phash', 'TEXT', 'Perceptual hash for duplicate detection'],
         ['original_filename', 'TEXT', ''],
         ['received_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('match_results — Deterministic Match Output',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['invoice_id', 'UUID', 'FK → invoices, not null, unique'],
         ['verdict', 'TEXT', 'clean | price_variance | qty_mismatch | no_po | unmatched_line | mixed'],
         ['tolerance_pct', 'DECIMAL(6,5)', 'Not null'],
         ['tolerance_abs', 'DECIMAL(12,2)', 'Not null'],
         ['expected_total', 'DECIMAL(12,2)', 'Not null'],
         ['total_delta', 'DECIMAL(12,2)', 'Not null'],
         ['amount_at_risk', 'DECIMAL(12,2)', 'Default 0'],
         ['lines_verified', 'INTEGER', 'Default 0'],
         ['lines_total', 'INTEGER', 'Default 0'],
         ['computed_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('match_line_results — Per-Line Match Verdicts',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['match_result_id', 'UUID', 'FK → match_results, not null'],
         ['invoice_line_id', 'UUID', 'FK → invoice_lines, not null'],
         ['po_line_id', 'UUID', 'FK → po_lines, set null'],
         ['grn_qty', 'DECIMAL(12,3)', ''],
         ['accepted_qty', 'DECIMAL(12,3)', ''],
         ['expected_unit_price', 'DECIMAL(12,4)', ''],
         ['expected_source', 'TEXT', 'contract | po | none'],
         ['contract_price_id', 'UUID', 'FK → contract_prices, set null'],
         ['expected_amount', 'DECIMAL(12,2)', ''],
         ['delta_amount', 'DECIMAL(12,2)', ''],
         ['delta_pct', 'DECIMAL(8,5)', ''],
         ['allowed_amount', 'DECIMAL(12,2)', ''],
         ['verdict', 'TEXT', 'matched | price_variance | qty_over_receipt | qty_over_order | unmatched_line | favorable'],
         ['hold_amount', 'DECIMAL(12,2)', 'Default 0'],
         ['note', 'TEXT', ''],
     ]),
    ('exceptions — Exception Register',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['invoice_id', 'UUID', 'FK → invoices, not null'],
         ['type', 'TEXT', 'price_mismatch | qty_mismatch | duplicate_invoice | missing_po | missing_grn | failed_quality | unknown_supplier | incorrect_tax | bank_detail_change | extraction_uncertainty | overdue_invoice | contract_deviation'],
         ['status', 'TEXT', 'open | awaiting_vendor | disputed | resolved | escalated'],
         ['amount_at_risk', 'DECIMAL(12,2)', 'Default 0'],
         ['reason', 'TEXT', 'Not null'],
         ['recommended_resolution', 'TEXT', ''],
         ['assigned_to', 'UUID', 'FK → users, set null'],
         ['assigned_role', 'TEXT', 'clerk | manager | controller'],
         ['sla_due_at', 'TIMESTAMP', 'Not null'],
         ['resolved_at', 'TIMESTAMP', ''],
         ['created_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('exception_actions — One-Click Actions',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['exception_id', 'UUID', 'FK → exceptions, not null'],
         ['action', 'TEXT', 'approve | reject | request_clarification | hold_payment | accept_partial | escalate | reassign'],
         ['actor_id', 'UUID', 'FK → users, not null'],
         ['actor_role', 'TEXT', 'Not null'],
         ['decided_at', 'TIMESTAMP', 'Default now()'],
         ['comment', 'TEXT', ''],
         ['pay_amount', 'DECIMAL(12,2)', ''],
         ['hold_amount', 'DECIMAL(12,2)', ''],
     ]),
    ('approvals — Approval Records with Segregation of Duties',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['exception_id', 'UUID', 'FK → exceptions, not null'],
         ['actor_id', 'UUID', 'FK → users, not null'],
         ['action', 'TEXT', 'Not null'],
         ['pay_amount', 'DECIMAL(12,2)', ''],
         ['hold_amount', 'DECIMAL(12,2)', ''],
         ['comment', 'TEXT', ''],
         ['decided_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('audit_log — Hash-Chained Immutable Audit Trail',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'BIGINT', 'Primary key, auto-increment'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['at', 'TIMESTAMP', 'Default clock_timestamp()'],
         ['actor_type', 'TEXT', 'system | user | core | agent | mcp'],
         ['actor_id', 'TEXT', ''],
         ['action', 'TEXT', 'Not null'],
         ['entity_type', 'TEXT', 'Not null'],
         ['entity_id', 'TEXT', 'Not null'],
         ['before', 'JSON', 'Previous value'],
         ['after', 'JSON', 'New value'],
         ['reason', 'TEXT', ''],
         ['prev_hash', 'TEXT', 'SHA-256 of previous row'],
         ['hash', 'TEXT', 'SHA-256 of this row (not null)'],
     ]),
    ('payment_records — Payment Tracking (No Bank Execution)',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['invoice_id', 'UUID', 'FK → invoices, not null'],
         ['amount', 'DECIMAL(12,2)', 'Not null'],
         ['currency', 'CHAR(3)', 'Default MYR'],
         ['payment_date', 'DATE', 'Scheduled or actual'],
         ['status', 'TEXT', 'scheduled | paid | failed | cancelled'],
         ['method', 'TEXT', 'bank_transfer | cheque | cash | other'],
         ['reference', 'TEXT', ''],
         ['created_by', 'UUID', 'FK → users'],
         ['created_at', 'TIMESTAMP', 'Default now()'],
     ]),
    ('tolerance_policies — Configurable Matching Tolerances',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['pct', 'DECIMAL(6,5)', 'Default 0.02 (2%)'],
         ['abs_amount', 'DECIMAL(12,2)', 'Default 25.00'],
         ['effective_from', 'TIMESTAMP', 'Default now()'],
         ['created_by', 'UUID', 'FK → users, set null'],
     ]),
    ('uom_conversions — Configurable Unit of Measure Conversions',
     ['Column', 'Type', 'Constraints'],
     [
         ['id', 'UUID', 'Primary key'],
         ['org_id', 'UUID', 'FK → orgs, not null'],
         ['from_uom', 'TEXT', 'Not null'],
         ['to_uom', 'TEXT', 'Not null'],
         ['conversion_factor', 'DECIMAL(12,6)', 'Not null'],
         ['effective_from', 'DATE', 'Not null'],
         ['effective_to', 'DATE', ''],
     ]),
]

for title, headers, rows in schema_tables:
    add_heading(title, 3)
    add_table(headers, rows, widths_inches=[1.6, 1.4, 4.0])
    add_caption(title + ' — schema definition')

add_page_break()

# ============================================================================
# 7. API DESIGN
# ============================================================================

add_heading('7. API Design', 1)

add_body(
    'RESTful JSON API built with FastAPI. All endpoints are organization-scoped. Authentication via session-based '
    'auth. Rate limiting applied per organization.'
)

api_data = [
    ['POST', '/api/v1/orgs', 'Create a new organization (company setup)'],
    ['GET', '/api/v1/orgs/{org_id}', 'Get organization details and settings'],
    ['POST', '/api/v1/auth/login', 'User login (session-based)'],
    ['POST', '/api/v1/auth/logout', 'User logout'],
    ['GET', '/api/v1/users', 'List users in organization'],
    ['POST', '/api/v1/users', 'Create a user'],
    ['POST', '/api/v1/suppliers', 'Create a supplier'],
    ['GET', '/api/v1/suppliers', 'List suppliers with filters'],
    ['GET', '/api/v1/suppliers/{supplier_id}', 'Get supplier details'],
    ['PUT', '/api/v1/suppliers/{supplier_id}', 'Update supplier (audited)'],
    ['POST', '/api/v1/purchase-orders', 'Create a purchase order'],
    ['GET', '/api/v1/purchase-orders', 'List POs with filters'],
    ['GET', '/api/v1/purchase-orders/{po_id}', 'Get PO with lines and cumulative tracking'],
    ['PUT', '/api/v1/purchase-orders/{po_id}', 'Update PO'],
    ['POST', '/api/v1/goods-receipts', 'Create a goods receipt'],
    ['GET', '/api/v1/goods-receipts', 'List GRNs'],
    ['POST', '/api/v1/quality-inspections', 'Record quality inspection results'],
    ['POST', '/api/v1/documents/upload', 'Upload invoice/document'],
    ['GET', '/api/v1/invoices', 'List invoices with status filters'],
    ['GET', '/api/v1/invoices/{invoice_id}', 'Get invoice with lines and fields'],
    ['PUT', '/api/v1/invoices/{invoice_id}/fields/{field_id}', 'Correct extracted field (human review)'],
    ['POST', '/api/v1/invoices/{invoice_id}/match', 'Run deterministic matching'],
    ['GET', '/api/v1/invoices/{invoice_id}/match-result', 'Get match result'],
    ['GET', '/api/v1/exceptions', 'List exceptions'],
    ['GET', '/api/v1/exceptions/{exception_id}', 'Get exception detail'],
    ['POST', '/api/v1/exceptions/{exception_id}/actions', 'Take one-click action on exception'],
    ['POST', '/api/v1/exceptions/{exception_id}/approve', 'Approve exception (role-checked)'],
    ['POST', '/api/v1/payments', 'Record payment (no bank execution)'],
    ['GET', '/api/v1/payments/calendar', 'Payment calendar — upcoming obligations'],
    ['GET', '/api/v1/dashboard/kpis', 'Owner dashboard KPIs'],
    ['GET', '/api/v1/audit-log', 'Audit trail for organization'],
    ['GET', '/api/v1/audit-log/verify', 'Verify hash chain integrity'],
]
add_table(['Method', 'Endpoint', 'Description'], api_data, widths_inches=[0.8, 2.4, 3.8])

add_body(
    'All financial mutation endpoints (POST/PUT/PATCH on invoices, POs, payments, exceptions, approvals) require '
    'authentication and record an audit entry. Rate limiting: 100 requests per minute per organization by default, '
    'configurable.',
    align='left'
)

add_page_break()

# ============================================================================
# 8. AI ARCHITECTURE
# ============================================================================

add_heading('8. AI Architecture & Guardrails', 1)

add_body(
    'Simplified AI architecture with three capabilities. AI is optional — the application functions fully without '
    'it using manual entry and deterministic matching.'
)

ai_caps = [
    ('1. Document Classification & Extraction',
     'Classifies uploaded documents (invoice, PO, GRN, credit note, etc.) and extracts structured fields. Each field '
     'returns: value, confidence score, source document, page number, bounding box (when available), validation '
     'status. Provider-independent interface — supports local OCR, cloud AI, or manual entry fallback.'),
    ('2. Supplier & PO Identification Assistance',
     'Suggests supplier identity from extracted name using fuzzy matching. Suggests PO linkage from invoice number or '
     'PO reference. These are suggestions only — deterministic code makes the final linkage decision.'),
    ('3. Exception Explanation & Read-Only Copilot',
     'Drafts human-readable explanations for exceptions with citations to underlying records. Answers read-only '
     'finance questions (e.g., "How much do we owe this month?"). Never modifies financial data.'),
]
for name, desc in ai_caps:
    add_heading(name, 2)
    add_body(desc)

add_heading('AI Guardrails (Enforced in Domain Layer, Not LLM)', 2)

add_body('The LLM may:')
may_items = [
    'Classify documents',
    'Extract invoice information',
    'Suggest supplier identities',
    'Suggest PO/GRN associations',
    'Explain discrepancies',
    'Draft supplier communications',
    'Answer read-only questions about company records',
]
for item in may_items:
    add_bullet(item)

add_body('The LLM must NEVER:')
never_items = [
    'Approve payments',
    'Change financial balances',
    'Modify supplier bank details',
    'Override matching tolerances',
    'Release fraud or security holds',
    'Bypass approval hierarchy',
]
for item in never_items:
    add_bullet(item)

add_body(
    'All matching, duplicate blocking, and approval decisions are deterministic Python code with unit tests. The '
    'application remains fully usable when AI services are unavailable.',
    align='left'
)

add_page_break()

# ============================================================================
# 9. BUSINESS RULES
# ============================================================================

add_heading('9. Manufacturing Business Rules Engine', 1)

add_body(
    'Configurable business rules enforced deterministically. All rules are organization-configurable.'
)

rules_data = [
    ['No PO, no automatic approval', 'Invoices without a linked PO cannot be auto-approved; require manager review'],
    ['Invoice quantity cannot exceed accepted receipt quantity', 'Invoiced qty ≤ accepted qty (from quality inspection) unless authorized exception'],
    ['Supplier unit price must match PO price within tolerance', 'Price deviation beyond configured tolerance (%) or absolute amount triggers exception'],
    ['Duplicate supplier invoice numbers blocked', 'Same supplier + same normalized invoice number = hard duplicate block'],
    ['Changed supplier bank details trigger verification', 'Bank detail change creates verification exception; requires controller approval'],
    ['Credit notes linked to original transaction', 'Credit notes must reference the original invoice where possible'],
    ['Partial payments update outstanding balances', 'Each payment reduces outstanding balance; partial payment status tracked'],
    ['Retrospective POs are identifiable', 'POs created after invoice receipt flagged as retrospective'],
    ['Approval limits configurable by role', 'Manager limit (e.g., RM5,000), controller above that and for fraud holds'],
    ['Invoice creators cannot approve their own high-risk exceptions', 'Segregation of duties enforced in service layer'],
    ['Received ≠ Accepted', 'Quality inspection determines accepted quantity; received quantity alone does not authorize payment'],
    ['Never auto-approve on total match alone', 'Line-level matching required even when totals agree'],
]
add_table(['Rule', 'Description'], rules_data, widths_inches=[2.6, 4.4])

add_page_break()

# ============================================================================
# 10. SECURITY
# ============================================================================

add_heading('10. Security & Reliability Model', 1)

add_body(
    'Multi-tenant data isolation with org_id on every financial record. Authorization enforced in the service layer '
    '— never frontend filtering.'
)

security_items = [
    'Multi-tenant data isolation — every record belongs to an organization',
    'Role-based access control — viewer, clerk, manager, controller, admin',
    'Row-level security equivalent — service-layer org filtering on every query',
    'Secure file uploads — SHA-256 hash, file type validation, size limits',
    'Hash-chained audit log — every financial modification recorded with prev_hash chain',
    'Approval permissions — role-based limits, segregation of duties',
    'Encrypted sensitive information — bank details hashed, tax IDs hashed',
    'Secure environment variable handling — .env files, never in source code',
    'Input validation — Pydantic schemas on all API boundaries',
    'API authentication — session-based, rate limiting per organization',
    'Backup and recovery strategy — SQLite file backup, documented restore procedure',
    'Append-only audit — triggers restrict update/delete on audit_log',
]
for item in security_items:
    add_bullet(item)

add_body(
    'Every financial record modification must record: user, timestamp, entity, action, previous value, new value, '
    'reason, related document or transaction.',
    align='left'
)

add_page_break()

# ============================================================================
# 11. VERTICAL SLICE
# ============================================================================

add_heading('11. First Vertical Slice: RM10,000 Manufacturing Scenario', 1)

add_body(
    'The Phase 1 MVP delivers one complete manufacturing invoice-to-payment workflow:'
)

scenario_data = [
    ['Step', 'Action', 'System Behavior'],
    ['1', 'Create company', 'User creates an organization (e.g., "Precision Auto Components Sdn Bhd") with MYR currency and Malaysia tax settings'],
    ['2', 'Create supplier', 'User creates supplier "Berjaya Parts Sdn Bhd" with tax ID, contact info, bank details'],
    ['3', 'Create purchase order', 'PO PO-2026-0001: 1,000 pieces × RM10.00 = RM10,000.00, delivery date, payment terms'],
    ['4', 'Record goods receipt', 'GRN GRN-2026-0100 linked to PO: 700 pieces physically received'],
    ['5', 'Quality inspection', '600 pieces accepted, 100 pieces rejected, 0 pending. Accepted ≠ received'],
    ['6', 'Upload invoice', 'User uploads supplier invoice PDF: INV-88214, 1,000 pieces × RM10.00 = RM10,000.00'],
    ['7', 'Extract invoice', 'AI/OCR extracts header fields and line items with confidence scores and bounding boxes'],
    ['8', 'Link to supplier & PO', 'System matches supplier name and PO reference PO-2026-0001'],
    ['9', 'Match PO vs GRN vs Quality vs Invoice', 'Deterministic four-way match: PO (1,000 pcs), GRN (700 received), Quality (600 accepted), Invoice (1,000 pcs)'],
    ['10', 'Calculate supported/unsupported', '600 units supported (RM6,000), 400 units unsupported (RM4,000)'],
    ['11', 'Identify RM4,000 unsupported', 'Exception flagged: quantity mismatch — invoiced 1,000 exceeds accepted 600 by 400 units'],
    ['12', 'Create exception', 'Exception record: type=qty_mismatch, amount_at_risk=RM4,000, status=open'],
    ['13', 'Recommend hold', 'Recommendation: hold RM4,000, pay RM6,000. Confidence score with reasoning'],
    ['14', 'Human review', 'Authorized manager reviews evidence, approves partial payment, rejects remainder, or requests clarification'],
    ['15', 'Record audit', 'All changes logged in hash-chained audit trail with user, timestamp, before/after values'],
]
add_table(scenario_data[0], scenario_data[1:], widths_inches=[0.6, 1.8, 4.6])

add_body(
    'The system must NEVER silently approve the RM10,000 invoice. The RM10 unit price applies to accepted '
    'components. Matching rules are configurable, not hardcoded for this scenario.',
    align='left'
)

add_page_break()

# ============================================================================
# 12. IMPLEMENTATION PHASES
# ============================================================================

add_heading('12. Implementation Phases', 1)

phases_data = [
    ['Phase', 'Focus', 'Key Deliverables', 'Exit Criteria'],
    ['Phase 1 — Foundation', 'Project setup, backend, database, auth',
     'Python venv, FastAPI, SQLite, SQLAlchemy models, schema versioning, company/user model, authentication, roles',
     'Application launches, database persists after restart, user can log in with role'],
    ['Phase 2 — Manufacturing Records', 'Suppliers, POs, GRNs, quality, UOM',
     'Supplier management, PO creation/import, PO line items, GRN recording, quality inspection, UOM handling',
     'User can create supplier, PO, record GRN with accepted/rejected quantities'],
    ['Phase 3 — Matching Engine', 'Deterministic matching, exceptions',
     'Matching engine, cumulative quantity tracking, tolerances, duplicate detection, exception generation, automated tests',
     'Matching engine identifies RM4,000 unsupported amount in vertical slice scenario'],
    ['Phase 4 — Document Processing', 'Invoice upload, OCR, extraction',
     'Invoice upload, file validation, OCR/parsing interface, structured extraction, confidence scoring, human correction, supplier/PO identification',
     'User can upload invoice PDF, extract fields, correct low-confidence fields'],
    ['Phase 5 — Operational Workflow', 'Exceptions, approvals, audit, payments',
     'Exception management, approval workflow, invoice statuses (12 states), hash-chained audit log, payment tracking (no bank execution)',
     'Exception can be reviewed and resolved by authorized user, audit log records all changes'],
    ['Phase 6 — Frontend', 'Professional B2B UI',
     'React + Vite + Tailwind interface: dashboard, suppliers, POs, GRNs, invoice register, matching, exceptions, approvals, audit history',
     'Complete workflow navigable through UI, no nonfunctional buttons'],
    ['Phase 7 — AI Capabilities', 'Provider gateway, extraction, copilot',
     'Pluggable AI provider gateway, extraction assistance, exception explanations, read-only finance copilot',
     'AI features work when available; app fully functional when AI is unavailable'],
]
add_table(phases_data[0], phases_data[1:], widths_inches=[1.3, 1.5, 2.6, 1.6])

add_body(
    'Build incrementally. Keep the application runnable after each phase. Do not implement all phases simultaneously.',
    align='left'
)

add_page_break()

# ============================================================================
# 13. TESTING
# ============================================================================

add_heading('13. Testing Strategy (30+ Synthetic Scenarios)', 1)

add_body(
    'At least 30 synthetic manufacturing finance scenarios covering:'
)
test_scenarios = [
    'Exact match — PO, GRN, quality, and invoice all agree',
    'Price mismatch — invoice unit price differs from PO price',
    'Quantity mismatch — invoiced quantity exceeds accepted quantity',
    'Partial delivery — PO delivered in multiple shipments',
    'Multiple deliveries — several GRNs against one PO',
    'Multiple invoices against one PO — cumulative invoiced tracking',
    'Duplicate invoice — same supplier, same invoice number',
    'Missing PO — invoice with no linked PO',
    'Missing GRN — invoice with PO but no goods receipt',
    'Rejected goods — quality inspection rejects portion of delivery',
    'Tax discrepancy — incorrect tax calculation on invoice',
    'Credit note — credit note linked to original invoice',
    'UOM conversion — pieces vs kg vs boxes with conversion factors',
    'Currency discrepancy — invoice currency differs from PO currency',
    'Supplier bank detail change — triggers verification exception',
    'Incorrect supplier identity — unknown supplier on invoice',
    'Low-confidence extraction — field confidence below threshold enters review queue',
    'Partial payment — partial payment updates outstanding balance correctly',
    'Overdue invoice — past due date triggers overdue status',
    'Contract price deviation — invoice price differs from contract price',
    'Blanket PO — long-term PO with release schedules',
    'Split deliveries — one PO, multiple GRNs, multiple invoices',
    'Subcontracting PO — processing service rather than goods',
    'Four-way matching — PO vs GRN vs quality vs invoice all four compared',
    'Retrospective PO — PO created after invoice receipt',
    'Segregation of duties — invoice creator cannot approve own exception',
    'Multi-tenant isolation — Organization A cannot see Organization B records',
    'Audit integrity — hash chain verification after modifications',
    'Fallback without AI — manual entry, deterministic matching, human approval',
]
for s in test_scenarios:
    add_bullet(s)

add_body(
    'Automated tests for: money calculations, quantity calculations, matching logic, duplicate detection, approval '
    'permissions, status transitions, audit integrity, organization isolation, partial deliveries, partial payments. '
    'Financial rules must pass automated tests — a successful demo is not sufficient.',
    align='left'
)

add_page_break()

# ============================================================================
# 14. HARDWARE REQUIREMENTS
# ============================================================================

add_heading('14. Hardware Requirements & Resource Constraints', 1)

hw_data = [
    ['Component', 'Minimum', 'Recommended', 'Notes'],
    ['CPU', 'Intel i3 8th generation', 'Intel i3 8th gen or better', 'No server-grade CPU required'],
    ['RAM', '4 GB', '8 GB', 'Application must run comfortably on 4 GB'],
    ['Storage', '8 GB max footprint', '8 GB max footprint', 'Includes OS, dependencies, database, uploads'],
    ['OS', 'Windows 10/11', 'Windows 10/11', 'Native Windows application'],
    ['Docker', 'Not required', 'Not required', 'Zero-Docker design'],
    ['PostgreSQL', 'Not required', 'Optional migration path', 'SQLite for local MVP'],
    ['AI/Model', 'Not required (optional)', 'Optional cloud API key', 'Manual entry fallback always works'],
]
add_table(hw_data[0], hw_data[1:], widths_inches=[1.2, 1.4, 1.6, 2.8])

add_body('Design decisions for low-resource operation:', align='left')
low_res_items = [
    'No Docker or Kubernetes',
    'No microservices — monolithic FastAPI application',
    'No mandatory PostgreSQL — SQLite single file',
    'No mandatory vector database — SQLite FTS5',
    'No mandatory LangGraph — custom SQLite state machine',
    'No local large language models — cloud AI optional, manual entry fallback',
    'No heavy background services — lightweight workers only',
    'Max 8 GB disk footprint at scale',
]
for item in low_res_items:
    add_bullet(item)

add_page_break()

# ============================================================================
# 15. DEPLOYMENT
# ============================================================================

add_heading('15. Deployment & Operations', 1)

add_body('Local deployment on customer Windows machine. No cloud dependency for core operation.')

deploy_steps = [
    'Install Python 3.11+ (user-level install, no admin required)',
    'Create project-local virtual environment (.venv)',
    'Install dependencies from requirements.txt (FastAPI, SQLAlchemy, Pydantic, pytest, python-dotenv, etc.)',
    'Copy .env.example to .env and configure organization settings',
    'Initialize SQLite database (schema applied automatically on first run)',
    'Start backend: uvicorn app.main:app --port 8000',
    'Start frontend: npm run dev (React + Vite on port 3000)',
    'Access application at http://localhost:3000',
]
for s in deploy_steps:
    add_bullet(s)

add_body(
    'Backup strategy: Copy the SQLite database file and uploaded documents folder. Restore by copying back. '
    'Documented restore procedure included.',
    align='left'
)

add_body(
    'Operating costs: Minimal — only Python runtime, no database licenses, no container orchestration, optional AI '
    'API costs with daily cap.',
    align='left'
)

add_page_break()

# ============================================================================
# 16. RISKS
# ============================================================================

add_heading('16. Risk Management & Mitigations', 1)

risks_data = [
    ['Risk', 'Likelihood', 'Impact', 'Mitigation'],
    ['Financial calculation error', 'Low', 'Critical', 'Decimal-only arithmetic, comprehensive unit tests, scenario-based validation'],
    ['AI hallucination of financial data', 'Medium', 'Critical', 'AI is read-only, never approves payments, all financial decisions deterministic'],
    ['Duplicate payment', 'Low', 'High', 'SHA-256 file dedup, normalized invoice number matching, duplicate detection'],
    ['Data loss', 'Low', 'High', 'SQLite file backup, hash-chained audit log, documented restore'],
    ['Multi-tenant data leakage', 'Low', 'Critical', 'Service-layer org enforcement, tested isolation, no frontend-only security'],
    ['Hardware insufficient', 'Medium', 'Medium', 'SQLite, no Docker, 4 GB RAM target, 8 GB disk cap'],
    ['AI service unavailable', 'High', 'Low', 'Manual entry fallback, deterministic matching works without AI'],
    ['Regulatory non-compliance (SST/e-invoice)', 'Medium', 'Medium', 'Configurable tax, not claimed as compliance, verify before claiming'],
]
add_table(risks_data[0], risks_data[1:], widths_inches=[1.8, 1.0, 1.2, 3.0])

add_page_break()

# ============================================================================
# 17. REFERENCE COMPARISON
# ============================================================================

add_heading('17. Reference Repository Comparison & Attribution', 1)

add_body(
    'Two reference repositories were studied and their architectures reverse-engineered. Concepts were adapted '
    'independently — no source code copied verbatim.'
)

ref_data = [
    ['Dimension', 'Ledgic', 'Invoice-to-Pay Agent', 'TechBit Decision'],
    ['Database', 'Supabase Postgres + pgvector', 'In-memory only', 'SQLite (zero-config, 4GB RAM friendly)'],
    ['Workflow', 'Custom durable orchestrator', 'LangGraph (in-memory)', 'SQLite-backed state machine (persisted)'],
    ['Frontend', 'Next.js 16', 'Streamlit', 'React + Vite + TypeScript (lightweight)'],
    ['AI extraction', 'OpenAI Agents SDK', 'LiteParse / Docling', 'Pluggable provider interface (optional)'],
    ['Search', 'pgvector + HNSW', 'None', 'SQLite FTS5'],
    ['Audit', 'Hash-chained, immutable', 'Write audit log', 'Hash-chained, immutable, service-layer enforcement'],
    ['Matching', 'Per-line vs PO+GRN+contract', 'Header-level close_money', 'Per-line four-way (PO+GRN+Quality+Invoice)'],
    ['Multi-tenant', 'Orgs + RLS', 'Multi-company controls', 'org_id on all tables + service-layer enforcement'],
    ['Docker required', 'Yes', 'No', 'No'],
    ['Production-ready', 'Yes', 'Prototype', 'MVP target — production-oriented'],
]
add_table(ref_data[0], ref_data[1:], widths_inches=[1.2, 1.6, 1.6, 2.6])

add_body(
    'Attribution: This project incorporates design concepts from Ledgic (MIT License, © 2026 Ali Haider Nadeem) and '
    'Invoice-to-Pay Agent (MIT License, © 2026 mshojaei77). All business logic is independently implemented. No '
    'source code is copied verbatim. MIT license notices are retained for any adapted concepts.',
    align='left'
)

add_page_break()

# ============================================================================
# 18. OPEN DECISIONS
# ============================================================================

add_heading('18. Open Decisions & Assumptions', 1)

decisions_data = [
    ['Decision', 'Assumption', 'Status'],
    ['OCR provider', 'Tesseract (local) or cloud API; interface is provider-independent', 'Open'],
    ['AI provider', 'OpenAI-compatible API optional; local models not required on i3/4GB', 'Open'],
    ['Authentication', 'Session-based for MVP; Supabase Auth optional later', 'Open'],
    ['Deployment', 'Local Windows machine; no cloud hosting in MVP', 'Open'],
    ['SST / e-invoice (Malaysia)', 'Configurable tax fields included; compliance not claimed until verified', 'Open'],
    ['ERP integration', 'CSV/Excel import/export first-class; ERP adapters in Phase 3', 'Open'],
    ['WhatsApp integration', 'Phase 3 future feature', 'Open'],
]
add_table(decisions_data[0], decisions_data[1:], widths_inches=[1.8, 4.2, 1.0])

add_body(
    'If any technical decision is unclear, a sensible engineering decision is made, documented, and development '
    'continues. No stopping for minor uncertainties.',
    align='left'
)

add_page_break()

# ============================================================================
# 19. APPROVAL
# ============================================================================

add_heading('19. Approval & Build Authorization', 1)

add_body(
    'This specification is submitted for review. No code has been built yet. Build authorization is required before '
    'implementation begins.'
)

approval_data = [
    ['Role', 'Name', 'Signature', 'Date', 'Build Authorization'],
    ['Product Owner', '', '', '', '☐ Approved  ☐ Not Approved'],
    ['Technical Lead', '', '', '', '☐ Approved  ☐ Not Approved'],
    ['Finance / Compliance', '', '', '', '☐ Approved  ☐ Not Approved'],
]
add_table(approval_data[0], approval_data[1:], widths_inches=[1.5, 1.5, 1.2, 1.0, 1.8])

add_body(
    'Once approved, implementation begins with Phase 1 (Foundation) and proceeds through Phase 7 (AI Capabilities) '
    'per the implementation order in Section 12.',
    align='left'
)

# ============================================================================
# SAVE
# ============================================================================

output_path = 'C:\\Users\\karan\\Desktop\\TechBit-Manufacturing-AI\\TechBit-Specification-Sheet.docx'
doc.save(output_path)
print('Spec sheet saved to: ' + output_path)