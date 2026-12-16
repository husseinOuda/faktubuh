# database.py

import re
import sqlite3
import json
import hashlib
from contextlib import contextmanager
from datetime import datetime

DB_NAME = "invoices.db"

# ======================
# حالات الفواتير
# ======================
STATUS_PAID = "paid"
STATUS_UNPAID = "unpaid"
STATUS_CANCELLED = "cancelled"

INVOICE_STATUSES = {
    STATUS_PAID: "مدفوعة",
    STATUS_UNPAID: "غير مدفوعة",
    STATUS_CANCELLED: "ملغاة",
}


def status_label(status):
    """الاسم العربي للحالة (أي قيمة غير معروفة تعتبر غير مدفوعة)."""
    return INVOICE_STATUSES.get(status, INVOICE_STATUSES[STATUS_UNPAID])


# ======================
# الاتصال بقاعدة البيانات
# ======================
def connect():
    conn = sqlite3.connect(DB_NAME)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

# اتصال آمن: commit عند النجاح، rollback عند الخطأ، وإغلاق الاتصال دائماً
@contextmanager
def db_connection():
    conn = connect()

    try:
        yield conn
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

# ======================
# التشفير
# ======================
def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

# تقريب قيم مالية محفوظة في قاعدة البيانات.
# ======================
def _money(value):
    return round(float(value or 0), 2)

# حساب إجمالي الفاتورة بعد الخصم والضريبة
# ======================
def _calculate_invoice_totals(items, discount_percent=0, tax_percent=0):

    subtotal = _money(
        sum(float(item.get("total", 0)) for item in items)
    )

    discount_percent = _money(discount_percent)
    tax_percent = _money(tax_percent)

    discount_amount = _money(
        subtotal * discount_percent / 100
    )

    taxable_amount = _money(
        subtotal - discount_amount
    )

    tax_amount = _money(
        taxable_amount * tax_percent / 100
    )

    total = _money(
        taxable_amount + tax_amount
    )

    return {
        "subtotal": subtotal,
        "discount_percent": discount_percent,
        "discount_amount": discount_amount,
        "tax_percent": tax_percent,
        "tax_amount": tax_amount,
        "total": total,
    }

# ======================
# إنشاء الجداول
# ======================
def create_tables():
    conn = connect()
    cursor = conn.cursor()

    # المستخدمين
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE,
        password TEXT,
        role TEXT DEFAULT 'user'
    )
    """)

    # العملاء
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS clients (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE,
        phone TEXT,
        address TEXT DEFAULT '',
        email TEXT DEFAULT '',
        notes TEXT DEFAULT ''
    )
    """)

    # الفواتير
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS invoices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id INTEGER,
        items TEXT,
        subtotal REAL DEFAULT 0,
        discount_percent REAL DEFAULT 0,
        discount_amount REAL DEFAULT 0,
        tax_percent REAL DEFAULT 0,
        tax_amount REAL DEFAULT 0,
        total REAL DEFAULT 0,
        date TEXT,
        invoice_number TEXT,
        notes TEXT DEFAULT '',
        status TEXT DEFAULT 'unpaid',
        archived INTEGER DEFAULT 0,
        paid_by_receipts INTEGER DEFAULT 0,
        client_invoice_no TEXT DEFAULT '',
        payment_method TEXT DEFAULT '',
        payment_details TEXT DEFAULT '',
        FOREIGN KEY(client_id) REFERENCES clients(id)
    )
    """)

    # أصناف الفاتورة
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS invoice_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_id INTEGER,
        item_name TEXT,
        quantity REAL,
        price REAL,
        total REAL,
        description TEXT,
        barcode TEXT DEFAULT '',
        FOREIGN KEY(invoice_id) REFERENCES invoices(id)
    )
    """)
    
    _create_finance_tables(cursor)
    _create_purchase_tables(cursor)
    _create_settings_table(cursor)

    conn.commit()
    conn.close()


# ======================
# المستخدمين
# ======================
def create_user(username, password, role="user"):
    conn = connect()
    cursor = conn.cursor()

    hashed = hash_password(password)

    try:
        cursor.execute(
            "INSERT INTO users (username, password, role) VALUES (?, ?, ?)",
            (username, hashed, role)
        )
        conn.commit()
    except Exception as e:
        print("خطأ في إنشاء المستخدم:", e)

    conn.close()


def login(username, password):
    conn = connect()
    cursor = conn.cursor()

    hashed = hash_password(password)

    cursor.execute(
        "SELECT * FROM users WHERE username=? AND password=?",
        (username, hashed)
    )
    user = cursor.fetchone()

    # دعم كلمات المرور القديمة
    if not user:
        cursor.execute(
            "SELECT * FROM users WHERE username=? AND password=?",
            (username, password)
        )
        user = cursor.fetchone()

        if user:
            cursor.execute(
                "UPDATE users SET password=? WHERE username=?",
                (hashed, username)
            )
            conn.commit()

    conn.close()
    return user


# ======================
# العملاء
# ======================

# ======================
# تنظيف وفحص بيانات العميل (0.1.8)
# ======================
CLIENT_FIELDS = ("name", "phone", "address", "email", "notes")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_client_field(field, value):
    """يرجع القيمة المنظّفة أو يرفع ValueError برسالة عربية واضحة."""
    text = str(value or "").strip()

    if field == "name":
        if not text:
            raise ValueError("اسم العميل مطلوب")

    elif field == "email":
        if text and not _EMAIL_RE.match(text):
            raise ValueError(
                "صيغة البريد الإلكتروني غير صحيحة (مثال: name@example.com)"
            )

    elif field not in CLIENT_FIELDS:
        raise ValueError("حقل غير معروف")

    return text


# ➕ إضافة عميل
# ======================
def add_client(name, phone="", address="", email="", notes=""):
    """يضيف عميلاً ويرجع رقمه. يرفع ValueError عند التكرار أو بيانات خاطئة."""
    name = _clean_client_field("name", name)
    phone = _clean_client_field("phone", phone)
    address = _clean_client_field("address", address)
    email = _clean_client_field("email", email)
    notes = _clean_client_field("notes", notes)

    try:
        with db_connection() as conn:
            cursor = conn.execute(
                "INSERT INTO clients (name, phone, address, email, notes) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, phone, address, email, notes)
            )
            return cursor.lastrowid

    except sqlite3.IntegrityError:
        raise ValueError("اسم العميل موجود مسبقاً") from None


# 📋 جلب العملاء (الشكل القديم: id, name, phone — تعتمد عليه صفحات أخرى)
# ======================
def get_clients():
    conn = connect()
    cursor = conn.cursor()

    cursor.execute(
        """
        SELECT id, name, phone
        FROM clients
        ORDER BY id DESC
        """
    )

    data = cursor.fetchall()

    conn.close()
    return data


def get_invoice_info(invoice_id):
    conn = connect()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            invoices.id,
            invoices.invoice_number,
            clients.name,
            invoices.date,
            invoices.subtotal,
            invoices.discount_percent,
            invoices.discount_amount,
            invoices.tax_percent,
            invoices.tax_amount,
            invoices.total,
            invoices.notes,
            invoices.status,
            invoices.archived,
            COALESCE(invoices.client_invoice_no, ''),
            COALESCE(invoices.payment_method, ''),
            COALESCE(invoices.payment_details, '')

        FROM invoices

        LEFT JOIN clients
        ON invoices.client_id = clients.id

        WHERE invoices.id = ?
    """, (invoice_id,))

    data = cursor.fetchone()
    conn.close()

    if not data:
        return None

    keys = (
        "id",
        "invoice_number",
        "client",
        "date",
        "subtotal",
        "discount_percent",
        "discount_amount",
        "tax_percent",
        "tax_amount",
        "total",
        "notes",
        "status",
        "archived",
        "client_invoice_no",
        "payment_method",
        "payment_details",
    )

    return dict(zip(keys, data))

# 🔍 البحث عن العملاء (الاسم / الهاتف / البريد / العنوان)
# ======================
def search_clients(keyword):
    conn = connect()
    cursor = conn.cursor()

    like = f"%{keyword}%"

    cursor.execute(
        """
        SELECT id, name, phone
        FROM clients
        WHERE name LIKE ?
           OR phone LIKE ?
           OR COALESCE(email, '') LIKE ?
           OR COALESCE(address, '') LIKE ?
        ORDER BY id DESC
        """,
        (like, like, like, like)
    )

    data = cursor.fetchall()

    conn.close()
    return data


# ✏️ تعديل عميل
# ======================
def update_client(client_id, name, phone, address=None, email=None,
                  notes=None):
    """
    تعديل بيانات العميل. الحقول التي قيمتها None تبقى كما هي
    (فيبقى الاستدعاء القديم update_client(id, name, phone) صالحاً).
    """
    values = {
        "name": _clean_client_field("name", name),
        "phone": _clean_client_field("phone", phone),
    }

    for field, value in (("address", address), ("email", email),
                         ("notes", notes)):
        if value is not None:
            values[field] = _clean_client_field(field, value)

    assignments = ", ".join(f"{field}=?" for field in values)

    try:
        with db_connection() as conn:
            conn.execute(
                f"UPDATE clients SET {assignments} WHERE id=?",
                (*values.values(), client_id)
            )

    except sqlite3.IntegrityError:
        raise ValueError("اسم العميل موجود مسبقاً") from None


def update_client_field(client_id, field, value):
    """
    تعديل حقل واحد (للتعديل المباشر داخل الجدول).
    يرجع القيمة بعد التنظيف.
    """
    if field not in CLIENT_FIELDS:
        raise ValueError("هذا الحقل غير قابل للتعديل")

    cleaned = _clean_client_field(field, value)

    try:
        with db_connection() as conn:
            conn.execute(
                f"UPDATE clients SET {field}=? WHERE id=?",
                (cleaned, client_id)
            )

    except sqlite3.IntegrityError:
        raise ValueError("اسم العميل موجود مسبقاً") from None

    return cleaned


# ❌ حذف عميل
# ======================
def delete_client(client_id):
    with db_connection() as conn:
        cursor = conn.cursor()

        cursor.execute(
            "SELECT COUNT(*) FROM invoices WHERE client_id=?",
            (client_id,)
        )

        count = cursor.fetchone()[0]

        if count:
            raise ValueError(
                f"لا يمكن حذف عميل لديه فواتير (عدد الفواتير: {count}).\n"
                "احذف فواتيره أولاً."
            )

        cursor.execute(
            "SELECT COUNT(*) FROM receipts WHERE client_id=?",
            (client_id,)
        )

        receipts_count = cursor.fetchone()[0]

        if receipts_count:
            raise ValueError(
                f"لا يمكن حذف عميل لديه سندات قبض (عددها: {receipts_count}).\n"
                "احذف سنداته أولاً."
            )

        cursor.execute(
            "DELETE FROM clients WHERE id=?",
            (client_id,)
        )


# ======================================================================
# 0.1.8 — إدارة العملاء: الأرصدة، سجل الفواتير، كشف الحساب
# ======================================================================
#
# تعريف الرصيد (موجب = على العميل · سالب = للعميل):
#
#     الرصيد = المتبقي على فواتيره غير الملغاة
#              − الدفعات غير المطبّقة على فاتورة نشطة
#
#   الدفعات غير المطبّقة = سندات قبض فعّالة (دفعات على الحساب)
#                          + سندات فعّالة مرتبطة بفاتورة صارت ملغاة.
#   وهو يطابق ختام «كشف الحساب» تماماً، ويتّفق مع «ذمم العملاء» في اللوحة
#   المالية عندما لا توجد دفعات مقدّمة.

BALANCE_DEBIT = "debit"      # عليه (مدين)
BALANCE_CREDIT = "credit"    # له (دائن)
BALANCE_ZERO = "zero"        # مسدّد

BALANCE_LABELS = {
    BALANCE_DEBIT: "عليه",
    BALANCE_CREDIT: "له",
    BALANCE_ZERO: "مسدّد",
}


def balance_state(balance):
    balance = _money(balance)

    if balance > _EPS:
        return BALANCE_DEBIT

    if balance < -_EPS:
        return BALANCE_CREDIT

    return BALANCE_ZERO


def _empty_financials():
    return {
        "invoices_count": 0,
        "cancelled_count": 0,
        "archived_count": 0,
        "purchases": 0.0,
        "collected": 0.0,
        "remaining": 0.0,
        "advance": 0.0,
        "balance": 0.0,
        "balance_state": BALANCE_ZERO,
        "last_invoice_date": "",
        "last_receipt_date": "",
    }


def _client_financials(conn, client_id=None):
    """
    {client_id: ملخّص مالي} لكل العملاء، أو لعميل واحد.
    استعلامان فقط مهما كان عدد العملاء.
    """
    scope = "" if client_id is None else "AND i.client_id = ?"
    params = () if client_id is None else (client_id,)

    invoice_rows = conn.execute(
        f"""
        SELECT
            i.client_id, i.total, COALESCE(i.status, 'unpaid'),
            COALESCE(i.paid_by_receipts, 0), COALESCE(i.archived, 0),
            COALESCE(i.date, ''),
            COALESCE((
                SELECT SUM(r.amount) FROM receipts r
                WHERE r.invoice_id = i.id
                  AND COALESCE(r.status, 'active') = 'active'
            ), 0)
        FROM invoices i
        WHERE i.client_id IS NOT NULL {scope}
        """,
        params
    ).fetchall()

    result = {}

    def entry_for(cid):
        return result.setdefault(cid, _empty_financials())

    for cid, total, status, flag, archived, date, collected in invoice_rows:
        entry = entry_for(cid)

        if status == STATUS_CANCELLED:
            entry["cancelled_count"] += 1
            # ما حصّلناه على فاتورة صارت ملغاة يبقى رصيداً للعميل
            entry["advance"] += _money(collected)
            continue

        remaining = _invoice_remaining(total, status, flag, collected)

        entry["invoices_count"] += 1
        entry["archived_count"] += 1 if archived else 0
        entry["purchases"] += _money(total)
        entry["remaining"] += remaining

        if date > entry["last_invoice_date"]:
            entry["last_invoice_date"] = date

    receipt_scope = "" if client_id is None else "AND r.client_id = ?"

    for cid, amount, last_date in conn.execute(
        f"""
        SELECT r.client_id, SUM(r.amount), MAX(COALESCE(r.date, ''))
        FROM receipts r
        WHERE r.invoice_id IS NULL
          AND COALESCE(r.status, 'active') = 'active'
          {receipt_scope}
        GROUP BY r.client_id
        """,
        params
    ).fetchall():
        entry = entry_for(cid)
        entry["advance"] += _money(amount)

    for cid, last_date in conn.execute(
        f"""
        SELECT r.client_id, MAX(COALESCE(r.date, ''))
        FROM receipts r
        WHERE COALESCE(r.status, 'active') = 'active' {receipt_scope}
        GROUP BY r.client_id
        """,
        params
    ).fetchall():
        entry_for(cid)["last_receipt_date"] = last_date

    for entry in result.values():
        entry["purchases"] = _money(entry["purchases"])
        entry["remaining"] = _money(entry["remaining"])
        entry["advance"] = _money(entry["advance"])
        entry["collected"] = _money(entry["purchases"] - entry["remaining"])
        entry["balance"] = _money(entry["remaining"] - entry["advance"])
        entry["balance_state"] = balance_state(entry["balance"])

    return result


_CLIENT_SELECT = (
    "SELECT id, name, COALESCE(phone, ''), COALESCE(address, ''), "
    "COALESCE(email, ''), COALESCE(notes, '') FROM clients"
)


def _client_dict(row, financials):
    data = dict(zip(("id", "name", "phone", "address", "email", "notes"), row))
    data.update(financials.get(data["id"]) or _empty_financials())
    return data


def get_clients_full():
    """كل العملاء بكامل بياناتهم وملخصهم المالي (الأحدث أولاً)."""
    conn = connect()

    try:
        rows = conn.execute(_CLIENT_SELECT + " ORDER BY id DESC").fetchall()
        financials = _client_financials(conn)
    finally:
        conn.close()

    return [_client_dict(row, financials) for row in rows]


def get_client(client_id):
    """عميل واحد بكامل بياناته وملخصه المالي، أو None."""
    conn = connect()

    try:
        row = conn.execute(
            _CLIENT_SELECT + " WHERE id = ?", (client_id,)
        ).fetchone()

        if not row:
            return None

        financials = _client_financials(conn, client_id)
    finally:
        conn.close()

    return _client_dict(row, financials)


def get_client_invoices(client_id, archived=None):
    """
    سجل فواتير العميل (الأحدث أولاً) مع المحصّل والمتبقي.
    archived: None = الكل · False = النشطة · True = أرشيف العميل.
    """
    conn = connect()

    try:
        rows = conn.execute(
            """
            SELECT
                i.id, i.invoice_number, COALESCE(i.date, ''),
                COALESCE(i.subtotal, i.total), COALESCE(i.discount_amount, 0),
                COALESCE(i.tax_amount, 0), COALESCE(i.total, 0),
                COALESCE(i.notes, ''), COALESCE(i.status, 'unpaid'),
                COALESCE(i.archived, 0),
                COALESCE((
                    SELECT SUM(r.amount) FROM receipts r
                    WHERE r.invoice_id = i.id
                      AND COALESCE(r.status, 'active') = 'active'
                ), 0)
            FROM invoices i
            WHERE i.client_id = ?
            ORDER BY i.date DESC, i.id DESC
            """,
            (client_id,)
        ).fetchall()
    finally:
        conn.close()

    keys = ("id", "invoice_number", "date", "subtotal", "discount_amount",
            "tax_amount", "total", "notes", "status", "archived", "_coll")
    invoices = []

    for row in rows:
        invoice = dict(zip(keys, row))
        invoice["archived"] = int(invoice["archived"] or 0)

        if archived is not None and bool(invoice["archived"]) != bool(archived):
            continue

        collected, remaining = _collected_and_remaining(
            invoice["total"], invoice["status"], invoice.pop("_coll")
        )
        invoice["collected"] = collected
        invoice["remaining"] = remaining
        invoices.append(invoice)

    return invoices


def get_client_receipts(client_id):
    """سندات قبض العميل (الأحدث أولاً)."""
    conn = connect()

    try:
        rows = conn.execute(
            _RECEIPT_SELECT
            + " WHERE r.client_id = ? ORDER BY r.date DESC, r.id DESC",
            (client_id,)
        ).fetchall()
    finally:
        conn.close()

    return [_receipt_dict(row) for row in rows]


_KIND_ORDER = {"invoice": 0, "manual": 1, "receipt": 2}


def get_client_statement(client_id, start=None, end=None,
                         include_cancelled=True):
    """
    كشف حساب العميل بالتسلسل الزمني.

    يرجع قاموساً:
      opening        الرصيد الافتتاحي (قبل start)
      rows           [{date, kind, ref, description, debit, credit, balance,
                       invoice_id, receipt_id, cancelled}]
      total_debit / total_credit   مجاميع الفترة
      closing        الرصيد الختامي (موجب = على العميل)
      state          debit | credit | zero

    الأنواع: invoice (فاتورة، مدين) · receipt (سند قبض، دائن) ·
             manual (فاتورة حُدّدت «مدفوعة» يدوياً بلا سندات، دائن).
    الفواتير والسندات الملغاة تظهر بقيمة صفر وعلامة cancelled.
    """
    client = get_client(client_id)

    if not client:
        raise ValueError("العميل غير موجود")

    conn = connect()

    try:
        invoice_rows = conn.execute(
            """
            SELECT
                i.id, i.invoice_number, COALESCE(i.date, ''), i.total,
                COALESCE(i.status, 'unpaid'),
                COALESCE(i.paid_by_receipts, 0),
                COALESCE((
                    SELECT SUM(r.amount) FROM receipts r
                    WHERE r.invoice_id = i.id
                      AND COALESCE(r.status, 'active') = 'active'
                ), 0)
            FROM invoices i
            WHERE i.client_id = ?
            """,
            (client_id,)
        ).fetchall()

        receipt_rows = conn.execute(
            """
            SELECT
                r.id, r.receipt_number, COALESCE(r.date, ''), r.amount,
                COALESCE(r.status, 'active'), i.invoice_number,
                COALESCE(r.payment_method, 'cash'), COALESCE(r.notes, '')
            FROM receipts r
            LEFT JOIN invoices i ON i.id = r.invoice_id
            WHERE r.client_id = ?
            """,
            (client_id,)
        ).fetchall()
    finally:
        conn.close()

    entries = []

    for inv_id, number, date, total, status, flag, collected in invoice_rows:
        if status == STATUS_CANCELLED:
            if include_cancelled:
                entries.append({
                    "date": date, "kind": "invoice", "ref": number,
                    "description": "فاتورة ملغاة", "debit": 0.0,
                    "credit": 0.0, "invoice_id": inv_id, "receipt_id": None,
                    "cancelled": True, "_id": inv_id,
                })
            continue

        entries.append({
            "date": date, "kind": "invoice", "ref": number,
            "description": "فاتورة مبيعات", "debit": _money(total),
            "credit": 0.0, "invoice_id": inv_id, "receipt_id": None,
            "cancelled": False, "_id": inv_id,
        })

        manual = _money(total) - _money(collected)

        if status == STATUS_PAID and not flag and manual > _EPS:
            entries.append({
                "date": date, "kind": "manual", "ref": number,
                "description": "تسديد الفاتورة (حُدّدت مدفوعة يدوياً)",
                "debit": 0.0, "credit": _money(manual),
                "invoice_id": inv_id, "receipt_id": None,
                "cancelled": False, "_id": inv_id,
            })

    for rec_id, number, date, amount, status, inv_number, method, notes \
            in receipt_rows:
        cancelled = status == VOUCHER_CANCELLED

        if cancelled and not include_cancelled:
            continue

        text = (
            f"سند قبض عن فاتورة {inv_number}" if inv_number
            else "سند قبض — دفعة على الحساب"
        )

        if cancelled:
            text = text.replace("سند قبض", "سند قبض ملغى", 1)

        entries.append({
            "date": date, "kind": "receipt", "ref": number,
            "description": text,
            "debit": 0.0,
            "credit": 0.0 if cancelled else _money(amount),
            "invoice_id": None, "receipt_id": rec_id,
            "cancelled": cancelled, "_id": rec_id,
        })

    entries.sort(key=lambda e: (e["date"], _KIND_ORDER[e["kind"]], e["_id"]))

    opening = 0.0
    rows = []

    for entry in entries:
        date = entry["date"]

        if start and date < start:
            opening += entry["debit"] - entry["credit"]
            continue

        if end and date > end:
            continue

        rows.append(entry)

    opening = _money(opening)
    running = opening
    total_debit = total_credit = 0.0

    for entry in rows:
        running = _money(running + entry["debit"] - entry["credit"])
        entry["balance"] = running
        entry.pop("_id", None)
        total_debit += entry["debit"]
        total_credit += entry["credit"]

    return {
        "client": client,
        "start": start,
        "end": end,
        "opening": opening,
        "rows": rows,
        "total_debit": _money(total_debit),
        "total_credit": _money(total_credit),
        "closing": running,
        "state": balance_state(running),
    }


# ======================
# الفواتير
# ======================

# ➕ إضافة فاتورة
def save_invoice(client_id, date, items, tax_percent=0, discount_percent=0,
                 notes="", client_invoice_no="", payment_method="",
                 payment_details="", payments=None):
    """يحفظ فاتورة جديدة ويرجع رقمها (id). التفاصيل في save_invoice_full."""

    return save_invoice_full(
        client_id, date, items,
        tax_percent=tax_percent, discount_percent=discount_percent,
        notes=notes, client_invoice_no=client_invoice_no,
        payment_method=payment_method, payment_details=payment_details,
        payments=payments,
    )["id"]


def save_invoice_full(client_id, date, items, tax_percent=0,
                      discount_percent=0, notes="", client_invoice_no="",
                      payment_method="", payment_details="", payments=None):
    """
    ينشئ فاتورة، وإن وُجدت دفعات يُصدر لها سندات قبض في نفس المعاملة
    (فإن فشل أي جزء لا يُحفظ شيء).

    payments: قائمة {method, amount, reference} حيث method إمّا وسيلة دفع
    فعلية (RECEIPT_PAYMENT_METHODS) فيُصدَر بها سند قبض، أو "store_credit"
    فيُخصم المبلغ من رصيد العميل المحفوظ لدينا.
    ما لم يُدفع يبقى متبقياً على الفاتورة أي على حساب العميل.

    يرجع {"id", "invoice_number", "receipt_ids", "paid"}.
    """
    date = _clean_date(date)
    client_invoice_no = str(client_invoice_no or "").strip()
    payment_method = _clean_invoice_payment_method(payment_method)

    totals = _calculate_invoice_totals(
        items,
        discount_percent=discount_percent,
        tax_percent=tax_percent
    )

    lines = _clean_payment_lines(payments, totals["total"])

    invoice_number = generate_invoice_number()

    with db_connection() as conn:
        cursor = conn.cursor()

        if not conn.execute(
            "SELECT 1 FROM clients WHERE id = ?", (client_id,)
        ).fetchone():
            raise ValueError("العميل غير موجود")

        _check_client_invoice_no(conn, client_id, client_invoice_no)

        cursor.execute(
            """
            INSERT INTO invoices (
                client_id,
                subtotal,
                discount_percent,
                discount_amount,
                tax_percent,
                tax_amount,
                total,
                date,
                invoice_number,
                notes,
                client_invoice_no,
                payment_method,
                payment_details
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                client_id,
                totals["subtotal"],
                totals["discount_percent"],
                totals["discount_amount"],
                totals["tax_percent"],
                totals["tax_amount"],
                totals["total"],
                date,
                invoice_number,
                notes or "",
                client_invoice_no,
                payment_method,
                (payment_details or "").strip(),
            )
        )

        invoice_id = cursor.lastrowid

        _insert_invoice_items(cursor, invoice_id, items)

        receipt_ids = _record_invoice_payments(
            conn, cursor, client_id, invoice_id, invoice_number, date, lines
        )

        # الدفعات قد تغطي الإجمالي → تصبح الفاتورة «مدفوعة» تلقائياً
        _sync_invoice_payment(conn, invoice_id)

    return {
        "id": invoice_id,
        "invoice_number": invoice_number,
        "receipt_ids": receipt_ids,
        "paid": _money(sum(line["amount"] for line in lines)),
    }


# ----------------------
# أدوات الفاتورة الجديدة (0.2.0)
# ----------------------
def _insert_invoice_items(cursor, invoice_id, items):
    for item in items:
        cursor.execute("""
            INSERT INTO invoice_items
            (invoice_id, item_name, description, quantity, price, total,
             barcode)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            invoice_id,
            item["name"],
            item.get("desc", ""),
            item["qty"],
            item["price"],
            item["total"],
            str(item.get("barcode") or "").strip(),
        ))

    _remember_sale_products(cursor, items)


def _remember_sale_products(cursor, items):
    """يحفظ اسم الصنف ووصفه وآخر سعر بيع للأصناف ذات الباركود."""

    for item in items:
        barcode = str(item.get("barcode") or "").strip()

        if not barcode:
            continue

        cursor.execute(
            """
            INSERT INTO products (barcode, name, description, last_price,
                                  sale_price, updated_at)
            VALUES (?, ?, ?, 0, ?, date('now'))
            ON CONFLICT(barcode) DO UPDATE SET
                name = excluded.name,
                description = excluded.description,
                sale_price = excluded.sale_price,
                updated_at = excluded.updated_at
            """,
            (barcode, item["name"], item.get("desc", ""), item["price"])
        )


def get_product_for_sale(barcode):
    """
    الصنف المعروف لهذا الباركود (من أوامر الشراء أو فواتير سابقة):
    {barcode, name, desc, sale_price, purchase_price} أو None.
    sale_price = 0 إن لم يُبَع من قبل.
    """
    barcode = str(barcode or "").strip()

    if not barcode:
        return None

    conn = connect()

    try:
        row = conn.execute(
            "SELECT barcode, name, COALESCE(description, ''), "
            "COALESCE(sale_price, 0), COALESCE(last_price, 0) "
            "FROM products WHERE barcode = ?",
            (barcode,)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return None

    return {
        "barcode": row[0],
        "name": row[1],
        "desc": row[2],
        "sale_price": row[3],
        "purchase_price": row[4],
    }


def get_invoice_items_full(invoice_id):
    """أصناف الفاتورة كقواميس (تتضمن الباركود): name, desc, qty, price, total, barcode."""

    conn = connect()

    try:
        rows = conn.execute(
            """
            SELECT item_name, COALESCE(description, ''), quantity, price,
                   total, COALESCE(barcode, '')
            FROM invoice_items
            WHERE invoice_id = ?
            ORDER BY id
            """,
            (invoice_id,)
        ).fetchall()
    finally:
        conn.close()

    return [
        {
            "name": name, "desc": desc, "qty": qty, "price": price,
            "total": total, "barcode": barcode,
        }
        for name, desc, qty, price, total, barcode in rows
    ]


def next_client_invoice_number():
    """
    رقم فاتورة العميل المقترح: يبدأ من 1 ثم يتسلسل (أكبر رقم صرف + 1).
    الأرقام غير الرقمية المكتوبة يدوياً لا تؤثر على التسلسل.
    """
    conn = connect()

    try:
        rows = conn.execute(
            "SELECT client_invoice_no FROM invoices"
        ).fetchall()
    finally:
        conn.close()

    last = 0

    for (number,) in rows:
        text = str(number or "").strip()

        if text.isdigit():
            last = max(last, int(text))

    return str(last + 1)


def preview_invoice_number():
    """رقم الفاتورة التلقائي القادم (للعرض فقط؛ يُحجز فعلياً عند الحفظ)."""
    return generate_invoice_number()


def _check_client_invoice_no(conn, client_id, number, exclude_invoice_id=None):
    """لا يتكرر رقم فاتورة العميل لنفس العميل بين الفواتير غير الملغاة."""

    if not number:
        return

    row = conn.execute(
        """
        SELECT invoice_number FROM invoices
        WHERE client_id = ?
          AND client_invoice_no = ?
          AND COALESCE(status, 'unpaid') != 'cancelled'
          AND (? IS NULL OR id != ?)
        """,
        (client_id, number, exclude_invoice_id, exclude_invoice_id)
    ).fetchone()

    if row:
        raise ValueError(
            f"رقم فاتورة العميل «{number}» مستخدم سابقاً لهذا العميل "
            f"في الفاتورة {row[0]}."
        )


def _clean_invoice_payment_method(value):
    method = str(value or "").strip()

    if method and method not in INVOICE_PAYMENT_METHODS:
        raise ValueError("طريقة الدفع غير صالحة")

    return method


def _clean_payment_lines(payments, total):
    """
    يتحقق من دفعات الفاتورة ويرجع الأسطر ذات المبلغ الموجب فقط.
    كل سطر: {method, amount, reference}. المجموع لا يتجاوز إجمالي الفاتورة.
    """
    lines = []

    for payment in payments or []:
        method = str(payment.get("method") or "").strip()

        try:
            amount = _money(payment.get("amount") or 0)
        except (TypeError, ValueError):
            raise ValueError("المبلغ المدفوع غير صالح") from None

        if amount != amount or amount < 0:
            raise ValueError("المبلغ المدفوع لا يمكن أن يكون سالباً")

        if amount <= _EPS:
            continue

        if method != "store_credit" and method not in RECEIPT_PAYMENT_METHODS:
            label = INVOICE_PAYMENT_METHODS.get(method, method or "؟")
            raise ValueError(
                f"«{label}» ليست وسيلة دفع فعلية.\n"
                "اختر وسيلة الدفع التي سُدِّد بها المبلغ المدفوع."
            )

        lines.append({
            "method": method,
            "amount": amount,
            "reference": str(payment.get("reference") or "").strip(),
        })

    paid = _money(sum(line["amount"] for line in lines))

    if paid > _money(total) + _EPS:
        raise ValueError(
            f"المبلغ المدفوع ({_fmt(paid)}) أكبر من إجمالي الفاتورة "
            f"({_fmt(total)})."
        )

    return lines


def _client_credit_sources(conn, client_id):
    """
    سندات القبض التي تُشكّل رصيد العميل لدينا (له):
    دفعات على الحساب بلا فاتورة + ما حُصِّل على فواتير صارت ملغاة.
    (نفس تعريف «الدفعات غير المطبّقة» في رصيد العميل.)
    """
    return conn.execute(
        """
        SELECT r.id, r.amount, r.receipt_number, r.date, r.payment_method,
               COALESCE(r.reference, ''), COALESCE(r.notes, '')
        FROM receipts r
        LEFT JOIN invoices i ON i.id = r.invoice_id
        WHERE r.client_id = ?
          AND COALESCE(r.status, 'active') = 'active'
          AND (r.invoice_id IS NULL
               OR COALESCE(i.status, 'unpaid') = 'cancelled')
        ORDER BY COALESCE(r.date, ''), r.id
        """,
        (client_id,)
    ).fetchall()


def get_client_store_credit(client_id):
    """رصيد المتجر المتاح للعميل (دفعات مقدّمة ومبالغ مسترجعة محفوظة لدينا)."""

    if not client_id:
        return 0.0

    conn = connect()

    try:
        sources = _client_credit_sources(conn, client_id)
    finally:
        conn.close()

    return _money(sum(row[1] or 0 for row in sources))


def _apply_store_credit(conn, cursor, client_id, invoice_id,
                        invoice_number, amount):
    """
    يسدّد جزءاً من الفاتورة من رصيد العميل المحفوظ، بلا أي حركة نقدية جديدة:
    السند الذي يكفي بالكامل يُربَط بالفاتورة، والسند الأكبر من المطلوب
    يُقتطع منه جزء بسند جديد بنفس تاريخه ووسيلته. هكذا ينقص رصيد العميل
    بقدر ما سُدِّد، دون احتساب المبلغ مرتين في المقبوضات.
    يرجع أرقام السندات المربوطة بالفاتورة.
    """
    need = _money(amount)
    linked = []

    for rid, ramount, number, rdate, method, reference, rnotes in \
            _client_credit_sources(conn, client_id):

        if need <= _EPS:
            break

        ramount = _money(ramount)
        take = min(ramount, need)
        suffix = f"رصيد مُطبَّق على الفاتورة {invoice_number}"

        if take >= ramount - _EPS:
            conn.execute(
                "UPDATE receipts SET invoice_id = ?, notes = ? WHERE id = ?",
                (
                    invoice_id,
                    f"{rnotes} | {suffix}".strip(" |"),
                    rid,
                )
            )
            linked.append(rid)
        else:
            conn.execute(
                "UPDATE receipts SET amount = ? WHERE id = ?",
                (_money(ramount - take), rid)
            )
            linked.append(_insert_receipt(
                cursor, client_id, invoice_id, take, rdate, method,
                reference, f"مقتطع من السند {number} — {suffix}"
            ))

        need = _money(need - take)

    if need > _EPS:
        raise ValueError(
            "رصيد العميل المحفوظ لا يكفي لهذا المبلغ "
            f"(ينقص {_fmt(need)})."
        )

    return linked


def _insert_receipt(cursor, client_id, invoice_id, amount, date, method,
                    reference, notes):
    number = _next_number(cursor, "receipts", "receipt_number", "RC")

    cursor.execute(
        """
        INSERT INTO receipts (
            receipt_number, client_id, invoice_id, amount, date,
            payment_method, reference, notes, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active')
        """,
        (
            number, client_id, invoice_id or None, amount, date, method,
            (reference or "").strip(), (notes or "").strip()
        )
    )

    return cursor.lastrowid


def _record_invoice_payments(conn, cursor, client_id, invoice_id,
                             invoice_number, date, lines):
    """يُصدر سندات القبض لدفعات الفاتورة الجديدة. يرجع أرقام السندات."""

    receipt_ids = []

    for line in lines:
        if line["method"] == "store_credit":
            receipt_ids += _apply_store_credit(
                conn, cursor, client_id, invoice_id, invoice_number,
                line["amount"]
            )
            continue

        receipt_ids.append(_insert_receipt(
            cursor, client_id, invoice_id, line["amount"], date,
            line["method"], line["reference"],
            f"دفعة عند إنشاء الفاتورة {invoice_number}"
        ))

    return receipt_ids


# ======================
# 📋 جلب الفواتير
# ======================
def get_invoices():
    conn = connect()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            invoices.id,
            invoices.invoice_number,
            clients.name,
            invoices.date,
            invoices.subtotal,
            invoices.discount_percent,
            invoices.discount_amount,
            invoices.tax_percent,
            invoices.tax_amount,
            invoices.total,
            invoices.notes,
            invoices.status,
            invoices.archived,
            COALESCE(invoices.client_invoice_no, ''),
            COALESCE(invoices.payment_method, ''),
            COALESCE(invoices.payment_details, '')

        FROM invoices

        JOIN clients
        ON invoices.client_id = clients.id

        ORDER BY invoices.id DESC
    """)

    rows = cursor.fetchall()
    conn.close()

    keys = (
        "id",
        "invoice_number",
        "client",
        "date",
        "subtotal",
        "discount_percent",
        "discount_amount",
        "tax_percent",
        "tax_amount",
        "total",
        "notes",
        "status",
        "archived",
        "client_invoice_no",
        "payment_method",
        "payment_details",
    )

    invoices = [dict(zip(keys, row)) for row in rows]

    collected_map = get_collected_by_invoice()

    for invoice in invoices:
        invoice["status"] = invoice["status"] or STATUS_UNPAID
        invoice["archived"] = int(invoice["archived"] or 0)

        collected, remaining = _collected_and_remaining(
            invoice["total"], invoice["status"],
            collected_map.get(invoice["id"], 0)
        )
        invoice["collected"] = collected
        invoice["remaining"] = remaining

    return invoices

# جلب الفاتورة حسب الرقم 
# ======================
def get_invoice_by_id(invoice_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute("""
        SELECT *
        FROM invoices
        WHERE id = ?
    """, (invoice_id,))

    invoice = cursor.fetchone()

    conn.close()

    return invoice

# جلب عناصر الفاتورة 
# ======================
def get_invoice_items(invoice_id):
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute("""
        SELECT 
            item_name,
            description,
            quantity,
            price,
            total
        FROM invoice_items
        WHERE invoice_id = ?
    """, (invoice_id,))

    items = cursor.fetchall()
    conn.close()

    return items

# ❌ حذف فاتورة
# ======================
def delete_invoice(invoice_id):
    with db_connection() as conn:
        cursor = conn.cursor()

        cursor.execute(
            "SELECT COUNT(*) FROM receipts WHERE invoice_id=?",
            (invoice_id,)
        )

        linked = cursor.fetchone()[0]

        if linked:
            raise ValueError(
                f"لا يمكن حذف فاتورة مرتبطة بسندات قبض (عددها: {linked}).\n"
                "احذف السندات المرتبطة بها أولاً، أو ألغِ الفاتورة بدلاً من حذفها."
            )

        cursor.execute(
            "DELETE FROM invoice_items WHERE invoice_id=?",
            (invoice_id,)
        )

        cursor.execute(
            "DELETE FROM invoices WHERE id=?",
            (invoice_id,)
        )

# ✏️ تعديل فاتورة
# ======================
def update_invoice(invoice_id, client_id, items, tax_percent=0,
                   discount_percent=0, notes="", client_invoice_no=None,
                   date=None):
    """
    يعدّل فاتورة موجودة. client_invoice_no و date اختياريان:
    None = بلا تغيير. (الدفعات تُدار من سندات القبض لا من هنا.)
    """
    totals = _calculate_invoice_totals(
        items,
        discount_percent=discount_percent,
        tax_percent=tax_percent
    )

    with db_connection() as conn:
        cursor = conn.cursor()

        extra_sql = ""
        extra_params = []

        if client_invoice_no is not None:
            client_invoice_no = str(client_invoice_no).strip()
            _check_client_invoice_no(
                conn, client_id, client_invoice_no,
                exclude_invoice_id=invoice_id
            )
            extra_sql += ", client_invoice_no=?"
            extra_params.append(client_invoice_no)

        if date is not None:
            extra_sql += ", date=?"
            extra_params.append(_clean_date(date))

        cursor.execute(
            f"""
            UPDATE invoices
            SET
                client_id=?,
                subtotal=?,
                discount_percent=?,
                discount_amount=?,
                tax_percent=?,
                tax_amount=?,
                total=?,
                notes=?
                {extra_sql}
            WHERE id=?
            """,
            (
                client_id,
                totals["subtotal"],
                totals["discount_percent"],
                totals["discount_amount"],
                totals["tax_percent"],
                totals["tax_amount"],
                totals["total"],
                notes or "",
                *extra_params,
                invoice_id
            )
        )

        cursor.execute(
            "DELETE FROM invoice_items WHERE invoice_id=?",
            (invoice_id,)
        )

        _insert_invoice_items(cursor, invoice_id, items)

        # المجموع قد تغيّر → أعد مطابقة حالة الدفع مع سندات القبض
        _sync_invoice_payment(conn, invoice_id)


# ======================
# 🏷️ حالة الفاتورة (مدفوعة / غير مدفوعة / ملغاة)
# ======================
def _as_id_list(invoice_ids):
    if isinstance(invoice_ids, (list, tuple, set)):
        return [int(i) for i in invoice_ids]
    return [int(invoice_ids)]


def set_invoice_status(invoice_ids, status):
    """تغيير حالة فاتورة واحدة أو عدة فواتير. يرجع عدد الفواتير المعدّلة."""

    if status not in INVOICE_STATUSES:
        raise ValueError(f"حالة غير صالحة: {status}")

    ids = _as_id_list(invoice_ids)

    if not ids:
        return 0

    with db_connection() as conn:
        cursor = conn.cursor()

        cursor.executemany(
            "UPDATE invoices SET status=?, paid_by_receipts=0 WHERE id=?",
            [(status, invoice_id) for invoice_id in ids]
        )

        return cursor.rowcount


# ======================
# 🗄️ أرشفة الفواتير
# ======================
def set_invoice_archived(invoice_ids, archived=True):
    """أرشفة فاتورة/عدة فواتير أو إلغاء أرشفتها (بدون حذف أي بيانات)."""

    ids = _as_id_list(invoice_ids)

    if not ids:
        return 0

    with db_connection() as conn:
        cursor = conn.cursor()

        cursor.executemany(
            "UPDATE invoices SET archived=? WHERE id=?",
            [(1 if archived else 0, invoice_id) for invoice_id in ids]
        )

        return cursor.rowcount


# ======================
# إنشاء رقم فاتورة احترافي
# ======================
def generate_invoice_number():

    conn = connect()

    cursor = conn.cursor()

    year = datetime.now().year

    # أرقام هذه السنة فقط (كل سنة تبدأ من 0001)
    cursor.execute(
        "SELECT invoice_number FROM invoices WHERE invoice_number LIKE ?",
        (f"INV-{year}-%",)
    )

    # أكبر رقم تسلسلي مستخدم (الجزء الأخير من INV-2026-0014)
    last = 0

    for (number,) in cursor.fetchall():
        try:
            last = max(last, int(str(number).split("-")[-1]))
        except ValueError:
            continue

    count = last + 1

    invoice_number = f"INV-{year}-{count:04d}"

    conn.close()

    return invoice_number

def get_total_profit():
    conn = connect()
    cursor = conn.cursor()

    # الفواتير الملغاة لا تدخل في الإجمالي
    cursor.execute(
        "SELECT SUM(total) FROM invoices "
        "WHERE COALESCE(status, 'unpaid') != 'cancelled'"
    )
    result = cursor.fetchone()[0]

    conn.close()
    return result if result else 0


def get_profit_by_date(start, end):
    conn = connect()
    cursor = conn.cursor()

    cursor.execute("""
    SELECT SUM(total) FROM invoices
    WHERE date BETWEEN ? AND ?
    AND COALESCE(status, 'unpaid') != 'cancelled'
    """, (start, end))

    result = cursor.fetchone()[0]

    conn.close()
    return result if result else 0

# ======================
# ترقية قاعدة البيانات
# ======================
def _add_column_if_missing(cursor, table, column, definition):
    cursor.execute(f"PRAGMA table_info({table})")

    if not any(row[1] == column for row in cursor.fetchall()):
        cursor.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
        )


def _clients_name_is_unique(cursor):
    cursor.execute("PRAGMA index_list(clients)")

    for row in cursor.fetchall():
        index_name, is_unique = row[1], row[2]

        if not is_unique:
            continue

        cursor.execute(f"PRAGMA index_info('{index_name}')")

        if [col[2] for col in cursor.fetchall()] == ["name"]:
            return True

    return False


def migrate_database():
    """يجعل أي قاعدة قديمة مطابقة للمخطط الكامل في create_tables."""

    with db_connection() as conn:
        cursor = conn.cursor()

        _add_column_if_missing(cursor, "clients", "phone", "TEXT")
        # 0.1.8 — بيانات العميل الموسّعة
        _add_column_if_missing(cursor, "clients", "address", "TEXT DEFAULT ''")
        _add_column_if_missing(cursor, "clients", "email", "TEXT DEFAULT ''")
        _add_column_if_missing(cursor, "clients", "notes", "TEXT DEFAULT ''")
        _add_column_if_missing(cursor, "invoices", "items", "TEXT")
        _add_column_if_missing(cursor, "invoices", "invoice_number", "TEXT")
        _add_column_if_missing(cursor, "invoices", "subtotal", "REAL DEFAULT 0")
        _add_column_if_missing(cursor, "invoices", "discount_percent", "REAL DEFAULT 0")
        _add_column_if_missing(cursor, "invoices", "discount_amount", "REAL DEFAULT 0")
        _add_column_if_missing(cursor, "invoices", "tax_percent", "REAL DEFAULT 0")
        _add_column_if_missing(cursor, "invoices", "tax_amount", "REAL DEFAULT 0")
        _add_column_if_missing(cursor, "invoices", "notes", "TEXT DEFAULT ''")
        _add_column_if_missing(cursor, "invoices", "status", "TEXT DEFAULT 'unpaid'")
        _add_column_if_missing(cursor, "invoices", "archived", "INTEGER DEFAULT 0")
        _add_column_if_missing(cursor, "invoice_items", "description", "TEXT")
        _add_column_if_missing(
            cursor, "invoices", "paid_by_receipts", "INTEGER DEFAULT 0"
        )
        # 0.2.0 — بيانات الفاتورة الموسّعة والدفع والباركود
        _add_column_if_missing(
            cursor, "invoices", "client_invoice_no", "TEXT DEFAULT ''"
        )
        _add_column_if_missing(
            cursor, "invoices", "payment_method", "TEXT DEFAULT ''"
        )
        _add_column_if_missing(
            cursor, "invoices", "payment_details", "TEXT DEFAULT ''"
        )
        _add_column_if_missing(
            cursor, "invoice_items", "barcode", "TEXT DEFAULT ''"
        )

        # جداول السندات والمصروفات (0.1.6) — آمنة على القواعد القديمة
        _create_finance_tables(cursor)
        _create_purchase_tables(cursor)
        _create_settings_table(cursor)

        # تحديث الفواتير القديمة
        cursor.execute("""
            UPDATE invoices
            SET
                subtotal = COALESCE(subtotal, total),
                discount_percent = COALESCE(discount_percent, 0),
                discount_amount = COALESCE(discount_amount, 0),
                tax_percent = COALESCE(tax_percent, 0),
                tax_amount = COALESCE(tax_amount, 0),
                notes = COALESCE(notes, ''),
                status = COALESCE(status, 'unpaid'),
                archived = COALESCE(archived, 0)
        """)

        # منع تكرار أسماء العملاء في القواعد القديمة
        if not _clients_name_is_unique(cursor):
            try:
                cursor.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_clients_name "
                    "ON clients(name)"
                )
            except sqlite3.IntegrityError:
                print(
                    "تنبيه: توجد أسماء عملاء مكررة، لم يُفرض منع التكرار. "
                    "عدّل الأسماء المكررة ثم أعد تشغيل البرنامج."
                )


# ======================================================================
# 0.1.6 — سندات القبض / سندات الصرف / المصروفات / المالية
# ======================================================================

# حالة السند (قبض أو صرف)
VOUCHER_ACTIVE = "active"
VOUCHER_CANCELLED = "cancelled"

VOUCHER_STATUSES = {
    VOUCHER_ACTIVE: "فعّال",
    VOUCHER_CANCELLED: "ملغى",
}

# طرق الدفع (سندات الصرف والمصروفات والمشتريات)
PAYMENT_METHODS = {
    "cash": "نقداً",
    "bank": "تحويل بنكي",
    "cheque": "شيك",
    "card": "بطاقة",
    "other": "أخرى",
}

# ----------------------------------------------------------------------
# 0.2.0 — طرق الدفع في الفواتير (بترتيب ظهورها في شاشة إنشاء الفاتورة)
# ----------------------------------------------------------------------
INVOICE_PAYMENT_METHODS = {
    "cash": "نقداً",
    "bank": "تحويل بنكي",
    "wallet": "محفظة",
    "card": "بطاقة",
    "cheque": "شيك",
    "crypto": "عملة رقمية (محافظ العملات الرقمية)",
    "credit": "آجل",
    "installment": "التقسيط",
    "points": "النقاط والمكافآت",
    "voucher": "القسائم والهدايا",
    "store_credit": "رصيد المتجر",
    "cod": "الدفع عند الاستلام",
    "direct_debit": "الخصم المباشر",
    "barter": "المقايضة والتسوية",
    "mixed": "الدفع المختلط",
    "gateway": "بوابات الدفع",
    "other": "أخرى",
}

# خيارات لا تُحصَّل فوراً: يبقى المتبقي على حساب العميل، وما يُدفع منها
# (دفعة مقدّمة مثلاً) يُسجَّل بإحدى وسائل الدفع الفعلية.
DEFERRED_METHODS = ("credit", "installment", "cod", "direct_debit")

# وسائل الدفع الفعلية التي يُصدَر بها سند قبض
RECEIPT_PAYMENT_METHODS = {
    code: INVOICE_PAYMENT_METHODS[code]
    for code in (
        "cash", "bank", "wallet", "card", "cheque", "crypto",
        "points", "voucher", "barter", "gateway", "other",
    )
}

# تسويات لا يدخل بها مال حقيقي: تُسدِّد الفاتورة ولا تدخل «صافي النقدية»
NON_CASH_METHODS = ("points", "voucher", "barter")

# كل الرموز المعروفة (للعرض والتحقق)
ALL_PAYMENT_METHODS = {**INVOICE_PAYMENT_METHODS, **PAYMENT_METHODS}

# حالة تسديد المصروف (تُحسب من سندات الصرف المرتبطة)
EXPENSE_UNPAID = "unpaid"
EXPENSE_PARTIAL = "partial"
EXPENSE_PAID = "paid"

EXPENSE_PAY_STATUSES = {
    EXPENSE_UNPAID: "غير مسدد",
    EXPENSE_PARTIAL: "مسدد جزئياً",
    EXPENSE_PAID: "مسدد",
}

DEFAULT_EXPENSE_CATEGORIES = [
    "رواتب وأجور",
    "إيجار",
    "كهرباء ومياه",
    "اتصالات وإنترنت",
    "مواصلات ومحروقات",
    "مشتريات ومواد",
    "صيانة",
    "تسويق وإعلان",
    "ضرائب ورسوم",
    "أخرى",
]

# هامش تقريب عند مقارنة المبالغ
_EPS = 0.005


def voucher_status_label(status):
    return VOUCHER_STATUSES.get(status, VOUCHER_STATUSES[VOUCHER_ACTIVE])


def payment_method_label(code):
    return ALL_PAYMENT_METHODS.get(code, PAYMENT_METHODS["other"])


def expense_pay_status_label(status):
    return EXPENSE_PAY_STATUSES.get(status, EXPENSE_PAY_STATUSES[EXPENSE_UNPAID])


# ======================
# تنظيف وفحص المدخلات
# ======================
def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _clean_date(value):
    text = str(value or "").strip() or _today()

    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise ValueError(
            "صيغة التاريخ غير صحيحة. استخدم YYYY-MM-DD مثل 2026-10-29"
        ) from None

    return text


def _clean_amount(value, field="المبلغ"):
    try:
        amount = _money(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} غير صالح") from None

    if amount != amount or amount <= 0:
        raise ValueError(f"{field} يجب أن يكون أكبر من صفر")

    return amount


def _clean_method(value):
    method = value or "cash"

    if method not in ALL_PAYMENT_METHODS:
        raise ValueError("طريقة الدفع غير صالحة")

    return method


def _fmt(value):
    return f"{_money(value):,.2f}"


# ======================
# الترقيم التلقائي (RC / PV / EX)
# ======================
def _next_number(cursor, table, column, prefix):
    """رقم تسلسلي لكل سنة، يُحسب داخل نفس المعاملة التي تُدرج السند."""

    year = datetime.now().year

    cursor.execute(
        f"SELECT {column} FROM {table} WHERE {column} LIKE ?",
        (f"{prefix}-{year}-%",)
    )

    last = 0

    for (number,) in cursor.fetchall():
        try:
            last = max(last, int(str(number).split("-")[-1]))
        except ValueError:
            continue

    return f"{prefix}-{year}-{last + 1:04d}"


# ======================
# إنشاء جداول المالية
# ======================
def _create_finance_tables(cursor):

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS expense_categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        expense_number TEXT,
        title TEXT NOT NULL,
        category_id INTEGER,
        supplier TEXT DEFAULT '',
        amount REAL DEFAULT 0,
        date TEXT,
        notes TEXT DEFAULT '',
        status TEXT DEFAULT 'active',
        FOREIGN KEY(category_id) REFERENCES expense_categories(id)
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS receipts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        receipt_number TEXT,
        client_id INTEGER NOT NULL,
        invoice_id INTEGER,
        amount REAL DEFAULT 0,
        date TEXT,
        payment_method TEXT DEFAULT 'cash',
        reference TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        status TEXT DEFAULT 'active',
        FOREIGN KEY(client_id) REFERENCES clients(id),
        FOREIGN KEY(invoice_id) REFERENCES invoices(id)
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS payment_vouchers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        voucher_number TEXT,
        payee TEXT NOT NULL,
        expense_id INTEGER,
        category_id INTEGER,
        amount REAL DEFAULT 0,
        date TEXT,
        payment_method TEXT DEFAULT 'cash',
        reference TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        status TEXT DEFAULT 'active',
        supplier_id INTEGER,
        purchase_order_id INTEGER,
        FOREIGN KEY(expense_id) REFERENCES expenses(id),
        FOREIGN KEY(category_id) REFERENCES expense_categories(id)
    )
    """)

    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_receipts_invoice ON receipts(invoice_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_receipts_client ON receipts(client_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_vouchers_expense "
        "ON payment_vouchers(expense_id)"
    )

    # تصنيفات افتراضية عند أول تشغيل فقط
    cursor.execute("SELECT COUNT(*) FROM expense_categories")

    if cursor.fetchone()[0] == 0:
        cursor.executemany(
            "INSERT OR IGNORE INTO expense_categories (name) VALUES (?)",
            [(name,) for name in DEFAULT_EXPENSE_CATEGORIES]
        )


# ======================
# 0.1.9 — جداول الموردين وأوامر الشراء واستلام البضاعة
# ======================
def _create_purchase_tables(cursor):
    """جداول الموردين وأوامر الشراء والاستلام + ربط سندات الصرف بالمورد/الأمر."""

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS suppliers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        phone TEXT DEFAULT '',
        email TEXT DEFAULT '',
        address TEXT DEFAULT '',
        notes TEXT DEFAULT ''
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS purchase_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        po_number TEXT,
        supplier_id INTEGER NOT NULL,
        supplier_invoice_no TEXT DEFAULT '',
        date TEXT,
        subtotal REAL DEFAULT 0,
        discount_percent REAL DEFAULT 0,
        discount_amount REAL DEFAULT 0,
        tax_percent REAL DEFAULT 0,
        tax_amount REAL DEFAULT 0,
        total REAL DEFAULT 0,
        notes TEXT DEFAULT '',
        status TEXT DEFAULT 'active',
        FOREIGN KEY(supplier_id) REFERENCES suppliers(id)
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS purchase_order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        purchase_order_id INTEGER NOT NULL,
        item_name TEXT,
        description TEXT DEFAULT '',
        quantity REAL DEFAULT 0,
        price REAL DEFAULT 0,
        total REAL DEFAULT 0,
        barcode TEXT DEFAULT '',
        FOREIGN KEY(purchase_order_id) REFERENCES purchase_orders(id)
    )
    """)

    # أصناف معروفة بالباركود: يتذكّرها البرنامج من أوامر الشراء المحفوظة
    # ليُكمل مسح الباركود اسم الصنف ووصفه وآخر سعر شراء تلقائياً
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        barcode TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        description TEXT DEFAULT '',
        last_price REAL DEFAULT 0,
        sale_price REAL DEFAULT 0,
        updated_at TEXT DEFAULT ''
    )
    """)

    # 0.2.0: آخر سعر بيع للصنف (يُستعمل عند مسح الباركود في الفواتير)
    _add_column_if_missing(
        cursor, "products", "sale_price", "REAL DEFAULT 0"
    )

    # قواعد 0.1.8 وما قبلها (وقواعد 0.1.9 الأولى): عمود الباركود في أصناف الأمر
    _add_column_if_missing(
        cursor, "purchase_order_items", "barcode", "TEXT DEFAULT ''"
    )

    # استلام البضاعة: مستند استلام (جزئي أو كامل) مقابل أمر شراء
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS goods_receipts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        receipt_number TEXT,
        purchase_order_id INTEGER NOT NULL,
        supplier_id INTEGER NOT NULL,
        date TEXT,
        notes TEXT DEFAULT '',
        status TEXT DEFAULT 'active',
        FOREIGN KEY(purchase_order_id) REFERENCES purchase_orders(id),
        FOREIGN KEY(supplier_id) REFERENCES suppliers(id)
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS goods_receipt_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        goods_receipt_id INTEGER NOT NULL,
        po_item_id INTEGER NOT NULL,
        quantity REAL DEFAULT 0,
        FOREIGN KEY(goods_receipt_id) REFERENCES goods_receipts(id),
        FOREIGN KEY(po_item_id) REFERENCES purchase_order_items(id)
    )
    """)

    # قواعد 0.1.8 وما قبلها: أعمدة الربط في سندات الصرف
    _add_column_if_missing(cursor, "payment_vouchers", "supplier_id", "INTEGER")
    _add_column_if_missing(
        cursor, "payment_vouchers", "purchase_order_id", "INTEGER"
    )

    for statement in (
        "CREATE INDEX IF NOT EXISTS idx_po_supplier "
        "ON purchase_orders(supplier_id)",
        "CREATE INDEX IF NOT EXISTS idx_po_items "
        "ON purchase_order_items(purchase_order_id)",
        "CREATE INDEX IF NOT EXISTS idx_vouchers_po "
        "ON payment_vouchers(purchase_order_id)",
        "CREATE INDEX IF NOT EXISTS idx_vouchers_supplier "
        "ON payment_vouchers(supplier_id)",
        "CREATE INDEX IF NOT EXISTS idx_grn_po "
        "ON goods_receipts(purchase_order_id)",
        "CREATE INDEX IF NOT EXISTS idx_grn_items "
        "ON goods_receipt_items(goods_receipt_id)",
        "CREATE INDEX IF NOT EXISTS idx_grn_po_item "
        "ON goods_receipt_items(po_item_id)",
    ):
        cursor.execute(statement)


# ======================
# المحصّل والمتبقي على الفواتير
# ======================
def _invoice_remaining(total, status, paid_by_receipts, collected):
    """
    المتبقي القابل للتحصيل على الفاتورة:
      - الملغاة: صفر
      - المدفوعة يدوياً (بدون سندات): صفر
      - غير ذلك: الإجمالي − المحصّل بسندات فعّالة
    """
    if status == STATUS_CANCELLED:
        return 0.0

    if status == STATUS_PAID and not paid_by_receipts:
        return 0.0

    return max(_money(total) - _money(collected), 0.0)


def _collected_and_remaining(total, status, collected):
    """(المحصّل، المتبقي) للعرض في جدول الفواتير."""

    total = _money(total)
    collected = _money(collected)

    if status == STATUS_CANCELLED:
        return collected, 0.0

    if status == STATUS_PAID:
        # المدفوعة تُعتبر محصّلة بالكامل (حتى لو دُفعت يدوياً)
        return max(collected, total), 0.0

    return collected, max(_money(total - collected), 0.0)


def get_collected_by_invoice():
    """{invoice_id: مجموع سندات القبض الفعّالة}"""

    conn = connect()

    try:
        rows = conn.execute(
            """
            SELECT invoice_id, SUM(amount)
            FROM receipts
            WHERE invoice_id IS NOT NULL
              AND COALESCE(status, 'active') = 'active'
            GROUP BY invoice_id
            """
        ).fetchall()
    finally:
        conn.close()

    return {invoice_id: _money(total) for invoice_id, total in rows}


def _active_collected(conn, invoice_id, exclude_receipt_id=None):
    row = conn.execute(
        """
        SELECT COALESCE(SUM(amount), 0)
        FROM receipts
        WHERE invoice_id = ?
          AND COALESCE(status, 'active') = 'active'
          AND (? IS NULL OR id != ?)
        """,
        (invoice_id, exclude_receipt_id, exclude_receipt_id)
    ).fetchone()

    return _money(row[0])


def _sync_invoice_payment(conn, invoice_id):
    """
    يطابق حالة الفاتورة مع سندات القبض:
      - غير مدفوعة + المحصّل ≥ الإجمالي  → مدفوعة (مع علامة paid_by_receipts)
      - مدفوعة بالسندات + نقص المحصّل    → غير مدفوعة
    الفواتير التي حُدّدت مدفوعة يدوياً لا تُمَس أبداً.
    """
    if not invoice_id:
        return

    row = conn.execute(
        "SELECT total, COALESCE(status, 'unpaid'), "
        "COALESCE(paid_by_receipts, 0) FROM invoices WHERE id = ?",
        (invoice_id,)
    ).fetchone()

    if not row:
        return

    total, status, flag = row
    collected = _active_collected(conn, invoice_id)
    covered = collected > 0 and collected >= _money(total) - _EPS

    if status == STATUS_UNPAID and covered:
        conn.execute(
            "UPDATE invoices SET status = ?, paid_by_receipts = 1 WHERE id = ?",
            (STATUS_PAID, invoice_id)
        )

    elif status == STATUS_PAID and flag and not covered:
        conn.execute(
            "UPDATE invoices SET status = ?, paid_by_receipts = 0 WHERE id = ?",
            (STATUS_UNPAID, invoice_id)
        )


# ======================================================================
# سندات القبض
# ======================================================================
_RECEIPT_SELECT = """
    SELECT
        r.id, r.receipt_number, r.client_id, c.name,
        r.invoice_id, i.invoice_number,
        r.amount, r.date, r.payment_method, r.reference, r.notes, r.status
    FROM receipts r
    LEFT JOIN clients c ON c.id = r.client_id
    LEFT JOIN invoices i ON i.id = r.invoice_id
"""

_RECEIPT_KEYS = (
    "id", "receipt_number", "client_id", "client",
    "invoice_id", "invoice_number",
    "amount", "date", "payment_method", "reference", "notes", "status",
)


def _receipt_dict(row):
    data = dict(zip(_RECEIPT_KEYS, row))
    data["status"] = data["status"] or VOUCHER_ACTIVE
    data["payment_method"] = data["payment_method"] or "cash"
    data["client"] = data["client"] or "-"
    data["reference"] = data["reference"] or ""
    data["notes"] = data["notes"] or ""
    return data


def get_receipts():
    conn = connect()

    try:
        rows = conn.execute(
            _RECEIPT_SELECT + " ORDER BY r.date DESC, r.id DESC"
        ).fetchall()
    finally:
        conn.close()

    return [_receipt_dict(row) for row in rows]


def get_receipt(receipt_id):
    conn = connect()

    try:
        row = conn.execute(
            _RECEIPT_SELECT + " WHERE r.id = ?", (receipt_id,)
        ).fetchone()
    finally:
        conn.close()

    return _receipt_dict(row) if row else None


def get_receipt_invoice_summary(receipt_id):
    """ملخص الفاتورة المرتبطة بالسند (للطباعة): الإجمالي/المحصّل/المتبقي."""

    receipt = get_receipt(receipt_id)

    if not receipt or not receipt["invoice_id"]:
        return None

    conn = connect()

    try:
        row = conn.execute(
            "SELECT total, COALESCE(status, 'unpaid'), "
            "COALESCE(paid_by_receipts, 0) FROM invoices WHERE id = ?",
            (receipt["invoice_id"],)
        ).fetchone()

        if not row:
            return None

        total, status, flag = row
        collected = _active_collected(conn, receipt["invoice_id"])
    finally:
        conn.close()

    # المتبقي بعد جميع السندات الفعّالة
    remaining = max(_money(total) - collected, 0.0)

    if status == STATUS_PAID and not flag:
        remaining = 0.0

    return {
        "total": _money(total),
        "collected": collected,
        "remaining": _money(remaining),
    }


def get_client_open_invoices(client_id, exclude_receipt_id=None):
    """
    فواتير العميل التي ما زال عليها متبقٍ، مع المحصّل والمتبقي.
    exclude_receipt_id: عند تعديل سند، لا يُحتسب مبلغه ضمن المحصّل.
    """
    conn = connect()

    try:
        rows = conn.execute(
            """
            SELECT
                i.id, i.invoice_number, i.date, i.total,
                COALESCE(i.status, 'unpaid'),
                COALESCE(i.paid_by_receipts, 0),
                COALESCE((
                    SELECT SUM(r.amount) FROM receipts r
                    WHERE r.invoice_id = i.id
                      AND COALESCE(r.status, 'active') = 'active'
                      AND (? IS NULL OR r.id != ?)
                ), 0)
            FROM invoices i
            WHERE i.client_id = ?
              AND COALESCE(i.status, 'unpaid') != 'cancelled'
            ORDER BY i.date, i.id
            """,
            (exclude_receipt_id, exclude_receipt_id, client_id)
        ).fetchall()
    finally:
        conn.close()

    result = []

    for inv_id, number, date, total, status, flag, collected in rows:
        remaining = _invoice_remaining(total, status, flag, collected)

        if remaining > _EPS:
            result.append({
                "id": inv_id,
                "invoice_number": number,
                "date": date,
                "total": _money(total),
                "collected": _money(collected),
                "remaining": _money(remaining),
            })

    return result


def _validate_receipt(conn, client_id, invoice_id, amount,
                      exclude_receipt_id=None):
    """يفحص العميل والفاتورة المرتبطة وأن المبلغ لا يتجاوز المتبقي."""

    if not client_id:
        raise ValueError("يرجى اختيار العميل")

    if not conn.execute(
        "SELECT 1 FROM clients WHERE id = ?", (client_id,)
    ).fetchone():
        raise ValueError("العميل غير موجود")

    if not invoice_id:
        return  # دفعة على الحساب بدون فاتورة

    row = conn.execute(
        "SELECT client_id, total, COALESCE(status, 'unpaid'), "
        "COALESCE(paid_by_receipts, 0), invoice_number "
        "FROM invoices WHERE id = ?",
        (invoice_id,)
    ).fetchone()

    if not row:
        raise ValueError("الفاتورة المرتبطة غير موجودة")

    inv_client, total, status, flag, number = row

    if inv_client != client_id:
        raise ValueError("الفاتورة المختارة لا تخص هذا العميل")

    if status == STATUS_CANCELLED:
        raise ValueError(f"الفاتورة {number} ملغاة ولا يمكن التحصيل عليها")

    collected = _active_collected(conn, invoice_id, exclude_receipt_id)
    remaining = _invoice_remaining(total, status, flag, collected)

    if remaining <= _EPS:
        raise ValueError(f"الفاتورة {number} مسددة بالكامل")

    if amount > remaining + _EPS:
        raise ValueError(
            f"المبلغ ({_fmt(amount)}) أكبر من المتبقي على الفاتورة "
            f"{number} ({_fmt(remaining)}).\n"
            "خفّض المبلغ، أو اجعل السند دفعة على الحساب بدون فاتورة."
        )


def add_receipt(client_id, amount, date=None, payment_method="cash",
                reference="", notes="", invoice_id=None):
    """إنشاء سند قبض. يرجع رقم السند (id)."""

    amount = _clean_amount(amount)
    date = _clean_date(date)
    method = _clean_method(payment_method)

    with db_connection() as conn:
        _validate_receipt(conn, client_id, invoice_id, amount)

        cursor = conn.cursor()
        number = _next_number(cursor, "receipts", "receipt_number", "RC")

        cursor.execute(
            """
            INSERT INTO receipts (
                receipt_number, client_id, invoice_id, amount, date,
                payment_method, reference, notes, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active')
            """,
            (
                number, client_id, invoice_id or None, amount, date,
                method, (reference or "").strip(), (notes or "").strip()
            )
        )

        receipt_id = cursor.lastrowid
        _sync_invoice_payment(conn, invoice_id)

    return receipt_id


def update_receipt(receipt_id, client_id, amount, date=None,
                   payment_method="cash", reference="", notes="",
                   invoice_id=None):

    amount = _clean_amount(amount)
    date = _clean_date(date)
    method = _clean_method(payment_method)

    with db_connection() as conn:
        row = conn.execute(
            "SELECT invoice_id, COALESCE(status, 'active') "
            "FROM receipts WHERE id = ?",
            (receipt_id,)
        ).fetchone()

        if not row:
            raise ValueError("السند غير موجود")

        old_invoice_id, status = row

        if status == VOUCHER_CANCELLED:
            raise ValueError("لا يمكن تعديل سند ملغى. أعد تفعيله أولاً.")

        _validate_receipt(
            conn, client_id, invoice_id, amount,
            exclude_receipt_id=receipt_id
        )

        conn.execute(
            """
            UPDATE receipts
            SET client_id=?, invoice_id=?, amount=?, date=?,
                payment_method=?, reference=?, notes=?
            WHERE id=?
            """,
            (
                client_id, invoice_id or None, amount, date,
                method, (reference or "").strip(), (notes or "").strip(),
                receipt_id
            )
        )

        for inv in {old_invoice_id, invoice_id}:
            _sync_invoice_payment(conn, inv)


def set_receipts_status(receipt_ids, status):
    """إلغاء سندات القبض أو إعادة تفعيلها. يرجع عدد السندات المتغيّرة."""

    if status not in VOUCHER_STATUSES:
        raise ValueError(f"حالة غير صالحة: {status}")

    ids = _as_id_list(receipt_ids)
    changed = 0

    with db_connection() as conn:
        for receipt_id in ids:
            row = conn.execute(
                "SELECT client_id, invoice_id, amount, receipt_number, "
                "COALESCE(status, 'active') FROM receipts WHERE id = ?",
                (receipt_id,)
            ).fetchone()

            if not row or row[4] == status:
                continue

            client_id, invoice_id, amount, number, _old = row

            if status == VOUCHER_ACTIVE:
                try:
                    _validate_receipt(
                        conn, client_id, invoice_id, amount,
                        exclude_receipt_id=receipt_id
                    )
                except ValueError as e:
                    raise ValueError(
                        f"تعذّرت إعادة تفعيل السند {number}:\n{e}"
                    ) from None

            conn.execute(
                "UPDATE receipts SET status = ? WHERE id = ?",
                (status, receipt_id)
            )
            _sync_invoice_payment(conn, invoice_id)
            changed += 1

    return changed


def delete_receipts(receipt_ids):
    """حذف نهائي لسندات القبض. يرجع عدد المحذوف."""

    ids = _as_id_list(receipt_ids)
    deleted = 0

    with db_connection() as conn:
        for receipt_id in ids:
            row = conn.execute(
                "SELECT invoice_id FROM receipts WHERE id = ?", (receipt_id,)
            ).fetchone()

            if not row:
                continue

            conn.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))
            _sync_invoice_payment(conn, row[0])
            deleted += 1

    return deleted


# ======================================================================
# تصنيفات المصروفات
# ======================================================================
def get_expense_categories():
    """[(id, name)]"""

    conn = connect()

    try:
        return conn.execute(
            "SELECT id, name FROM expense_categories ORDER BY name"
        ).fetchall()
    finally:
        conn.close()


def add_expense_category(name):
    name = (name or "").strip()

    if not name:
        raise ValueError("اسم التصنيف مطلوب")

    try:
        with db_connection() as conn:
            return conn.execute(
                "INSERT INTO expense_categories (name) VALUES (?)", (name,)
            ).lastrowid
    except sqlite3.IntegrityError:
        raise ValueError("هذا التصنيف موجود مسبقاً") from None


def rename_expense_category(category_id, name):
    name = (name or "").strip()

    if not name:
        raise ValueError("اسم التصنيف مطلوب")

    try:
        with db_connection() as conn:
            conn.execute(
                "UPDATE expense_categories SET name = ? WHERE id = ?",
                (name, category_id)
            )
    except sqlite3.IntegrityError:
        raise ValueError("هذا التصنيف موجود مسبقاً") from None


def delete_expense_category(category_id):
    with db_connection() as conn:
        used = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM expenses WHERE category_id = ?) +
                (SELECT COUNT(*) FROM payment_vouchers WHERE category_id = ?)
            """,
            (category_id, category_id)
        ).fetchone()[0]

        if used:
            raise ValueError(
                f"لا يمكن حذف تصنيف مستخدم ({used} عملية مرتبطة به)."
            )

        conn.execute(
            "DELETE FROM expense_categories WHERE id = ?", (category_id,)
        )


# ======================================================================
# المصروفات
# ======================================================================
_EXPENSE_KEYS = (
    "id", "expense_number", "title", "category_id", "category",
    "supplier", "amount", "date", "notes", "status", "paid",
)

_EXPENSE_SELECT = """
    SELECT
        e.id, e.expense_number, e.title, e.category_id, c.name,
        e.supplier, e.amount, e.date, e.notes,
        COALESCE(e.status, 'active'),
        COALESCE((
            SELECT SUM(v.amount) FROM payment_vouchers v
            WHERE v.expense_id = e.id
              AND COALESCE(v.status, 'active') = 'active'
        ), 0)
    FROM expenses e
    LEFT JOIN expense_categories c ON c.id = e.category_id
"""


def _expense_pay_status(amount, paid):
    amount, paid = _money(amount), _money(paid)

    if paid <= _EPS:
        return EXPENSE_UNPAID

    if paid >= amount - _EPS:
        return EXPENSE_PAID

    return EXPENSE_PARTIAL


def _expense_dict(row):
    data = dict(zip(_EXPENSE_KEYS, row))
    data["category"] = data["category"] or "غير مصنف"
    data["supplier"] = data["supplier"] or ""
    data["notes"] = data["notes"] or ""
    data["amount"] = _money(data["amount"])
    data["paid"] = _money(data["paid"])
    data["remaining"] = (
        0.0 if data["status"] == VOUCHER_CANCELLED
        else max(_money(data["amount"] - data["paid"]), 0.0)
    )
    data["pay_status"] = _expense_pay_status(data["amount"], data["paid"])
    return data


def get_expenses():
    conn = connect()

    try:
        rows = conn.execute(
            _EXPENSE_SELECT + " ORDER BY e.date DESC, e.id DESC"
        ).fetchall()
    finally:
        conn.close()

    return [_expense_dict(row) for row in rows]


def get_expense(expense_id):
    conn = connect()

    try:
        row = conn.execute(
            _EXPENSE_SELECT + " WHERE e.id = ?", (expense_id,)
        ).fetchone()
    finally:
        conn.close()

    return _expense_dict(row) if row else None


def get_unpaid_expenses(exclude_voucher_id=None):
    """
    المصروفات الفعّالة التي ما زال عليها متبقٍ للسداد.
    exclude_voucher_id: عند تعديل سند صرف لا يُحتسب مبلغه ضمن المدفوع.
    """
    conn = connect()

    try:
        rows = conn.execute(
            """
            SELECT
                e.id, e.expense_number, e.title, e.supplier, e.amount,
                COALESCE(c.name, 'غير مصنف'),
                COALESCE((
                    SELECT SUM(v.amount) FROM payment_vouchers v
                    WHERE v.expense_id = e.id
                      AND COALESCE(v.status, 'active') = 'active'
                      AND (? IS NULL OR v.id != ?)
                ), 0)
            FROM expenses e
            LEFT JOIN expense_categories c ON c.id = e.category_id
            WHERE COALESCE(e.status, 'active') = 'active'
            ORDER BY e.date, e.id
            """,
            (exclude_voucher_id, exclude_voucher_id)
        ).fetchall()
    finally:
        conn.close()

    result = []

    for exp_id, number, title, supplier, amount, category, paid in rows:
        remaining = _money(amount) - _money(paid)

        if remaining > _EPS:
            result.append({
                "id": exp_id,
                "expense_number": number,
                "title": title,
                "supplier": supplier or "",
                "category": category,
                "amount": _money(amount),
                "paid": _money(paid),
                "remaining": _money(remaining),
            })

    return result


def _check_category(conn, category_id):
    if category_id and not conn.execute(
        "SELECT 1 FROM expense_categories WHERE id = ?", (category_id,)
    ).fetchone():
        raise ValueError("تصنيف المصروف غير موجود")


def add_expense(title, amount, date=None, category_id=None, supplier="",
                notes="", pay_now=False, payment_method="cash", reference=""):
    """
    إضافة مصروف. مع pay_now=True يُنشأ معه سند صرف بكامل المبلغ في نفس
    المعاملة. يرجع (expense_id, voucher_id أو None).
    """
    title = (title or "").strip()

    if not title:
        raise ValueError("وصف المصروف مطلوب")

    amount = _clean_amount(amount)
    date = _clean_date(date)
    method = _clean_method(payment_method)
    supplier = (supplier or "").strip()

    with db_connection() as conn:
        _check_category(conn, category_id)

        cursor = conn.cursor()
        number = _next_number(cursor, "expenses", "expense_number", "EX")

        cursor.execute(
            """
            INSERT INTO expenses (
                expense_number, title, category_id, supplier,
                amount, date, notes, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active')
            """,
            (
                number, title, category_id or None, supplier,
                amount, date, (notes or "").strip()
            )
        )

        expense_id = cursor.lastrowid
        voucher_id = None

        if pay_now:
            voucher_id = _insert_payment_voucher(
                cursor,
                payee=supplier or title,
                amount=amount,
                date=date,
                method=method,
                reference=reference,
                notes=title,
                expense_id=expense_id,
                category_id=None,
            )

    return expense_id, voucher_id


def update_expense(expense_id, title, amount, date=None, category_id=None,
                   supplier="", notes=""):

    title = (title or "").strip()

    if not title:
        raise ValueError("وصف المصروف مطلوب")

    amount = _clean_amount(amount)
    date = _clean_date(date)

    with db_connection() as conn:
        row = conn.execute(
            "SELECT COALESCE(status, 'active') FROM expenses WHERE id = ?",
            (expense_id,)
        ).fetchone()

        if not row:
            raise ValueError("المصروف غير موجود")

        if row[0] == VOUCHER_CANCELLED:
            raise ValueError("لا يمكن تعديل مصروف ملغى. أعد تفعيله أولاً.")

        _check_category(conn, category_id)

        paid = _money(conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM payment_vouchers "
            "WHERE expense_id = ? AND COALESCE(status, 'active') = 'active'",
            (expense_id,)
        ).fetchone()[0])

        if amount < paid - _EPS:
            raise ValueError(
                f"لا يمكن تخفيض المبلغ إلى {_fmt(amount)} "
                f"لأن المدفوع فعلاً {_fmt(paid)}.\n"
                "عدّل أو ألغِ سندات الصرف المرتبطة أولاً."
            )

        conn.execute(
            """
            UPDATE expenses
            SET title=?, category_id=?, supplier=?, amount=?, date=?, notes=?
            WHERE id=?
            """,
            (
                title, category_id or None, (supplier or "").strip(),
                amount, date, (notes or "").strip(), expense_id
            )
        )


def set_expenses_status(expense_ids, status):
    """إلغاء مصروفات أو إعادة تفعيلها (الإلغاء يتطلب عدم وجود سندات فعّالة)."""

    if status not in VOUCHER_STATUSES:
        raise ValueError(f"حالة غير صالحة: {status}")

    ids = _as_id_list(expense_ids)
    changed = 0

    with db_connection() as conn:
        for expense_id in ids:
            row = conn.execute(
                "SELECT expense_number, COALESCE(status, 'active') "
                "FROM expenses WHERE id = ?",
                (expense_id,)
            ).fetchone()

            if not row or row[1] == status:
                continue

            if status == VOUCHER_CANCELLED:
                active = conn.execute(
                    "SELECT COUNT(*) FROM payment_vouchers "
                    "WHERE expense_id = ? "
                    "AND COALESCE(status, 'active') = 'active'",
                    (expense_id,)
                ).fetchone()[0]

                if active:
                    raise ValueError(
                        f"المصروف {row[0]} له {active} سند صرف فعّال.\n"
                        "ألغِ سندات الصرف المرتبطة به أولاً."
                    )

            conn.execute(
                "UPDATE expenses SET status = ? WHERE id = ?",
                (status, expense_id)
            )
            changed += 1

    return changed


def delete_expenses(expense_ids):
    """حذف نهائي للمصروفات التي ليس لها أي سند صرف."""

    ids = _as_id_list(expense_ids)
    deleted = 0

    with db_connection() as conn:
        for expense_id in ids:
            row = conn.execute(
                "SELECT expense_number FROM expenses WHERE id = ?",
                (expense_id,)
            ).fetchone()

            if not row:
                continue

            linked = conn.execute(
                "SELECT COUNT(*) FROM payment_vouchers WHERE expense_id = ?",
                (expense_id,)
            ).fetchone()[0]

            if linked:
                raise ValueError(
                    f"المصروف {row[0]} مرتبط بـ {linked} سند صرف.\n"
                    "احذف السندات أولاً، أو ألغِ المصروف بدلاً من حذفه."
                )

            conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
            deleted += 1

    return deleted


# ======================================================================
# سندات الصرف
# ======================================================================
_VOUCHER_KEYS = (
    "id", "voucher_number", "payee", "expense_id", "expense_number",
    "expense_title", "category_id", "category",
    "amount", "date", "payment_method", "reference", "notes", "status",
    "supplier_id", "purchase_order_id", "po_number",
)

_VOUCHER_SELECT = """
    SELECT
        v.id, v.voucher_number, v.payee, v.expense_id,
        e.expense_number, e.title,
        COALESCE(e.category_id, v.category_id), c.name,
        v.amount, v.date, v.payment_method, v.reference, v.notes,
        COALESCE(v.status, 'active'),
        v.supplier_id, v.purchase_order_id, po.po_number
    FROM payment_vouchers v
    LEFT JOIN expenses e ON e.id = v.expense_id
    LEFT JOIN purchase_orders po ON po.id = v.purchase_order_id
    LEFT JOIN expense_categories c
        ON c.id = COALESCE(e.category_id, v.category_id)
"""


def _voucher_dict(row):
    data = dict(zip(_VOUCHER_KEYS, row))
    data["payment_method"] = data["payment_method"] or "cash"
    data["category"] = data["category"] or "غير مصنف"
    data["reference"] = data["reference"] or ""
    data["notes"] = data["notes"] or ""
    return data


def get_payment_vouchers():
    conn = connect()

    try:
        rows = conn.execute(
            _VOUCHER_SELECT + " ORDER BY v.date DESC, v.id DESC"
        ).fetchall()
    finally:
        conn.close()

    return [_voucher_dict(row) for row in rows]


def get_payment_voucher(voucher_id):
    conn = connect()

    try:
        row = conn.execute(
            _VOUCHER_SELECT + " WHERE v.id = ?", (voucher_id,)
        ).fetchone()
    finally:
        conn.close()

    return _voucher_dict(row) if row else None


def get_voucher_expense_summary(voucher_id):
    """ملخص المصروف المرتبط بالسند (للطباعة): الإجمالي/المدفوع/المتبقي."""

    voucher = get_payment_voucher(voucher_id)

    if voucher and voucher.get("purchase_order_id"):
        return _po_payment_summary(voucher["purchase_order_id"])

    if not voucher or not voucher["expense_id"]:
        return None

    expense = get_expense(voucher["expense_id"])

    if not expense:
        return None

    return {
        "total": expense["amount"],
        "paid": expense["paid"],
        "remaining": expense["remaining"],
    }


def _validate_voucher(conn, expense_id, amount, category_id,
                      exclude_voucher_id=None):

    _check_category(conn, category_id)

    if not expense_id:
        return  # دفعة مستقلة غير مرتبطة بمصروف

    row = conn.execute(
        "SELECT amount, COALESCE(status, 'active'), expense_number "
        "FROM expenses WHERE id = ?",
        (expense_id,)
    ).fetchone()

    if not row:
        raise ValueError("المصروف المرتبط غير موجود")

    expense_amount, status, number = row

    if status == VOUCHER_CANCELLED:
        raise ValueError(f"المصروف {number} ملغى ولا يمكن الصرف عليه")

    paid = _money(conn.execute(
        """
        SELECT COALESCE(SUM(amount), 0) FROM payment_vouchers
        WHERE expense_id = ?
          AND COALESCE(status, 'active') = 'active'
          AND (? IS NULL OR id != ?)
        """,
        (expense_id, exclude_voucher_id, exclude_voucher_id)
    ).fetchone()[0])

    remaining = _money(expense_amount) - paid

    if remaining <= _EPS:
        raise ValueError(f"المصروف {number} مسدد بالكامل")

    if amount > remaining + _EPS:
        raise ValueError(
            f"المبلغ ({_fmt(amount)}) أكبر من المتبقي على المصروف "
            f"{number} ({_fmt(remaining)})."
        )


def _validate_po_payment(conn, purchase_order_id, amount,
                         exclude_voucher_id=None):
    """سند صرف مرتبط بأمر شراء: لا يتجاوز المتبقي على الأمر."""

    if not purchase_order_id:
        return

    row = conn.execute(
        "SELECT total, COALESCE(status, 'active'), po_number "
        "FROM purchase_orders WHERE id = ?",
        (purchase_order_id,)
    ).fetchone()

    if not row:
        raise ValueError("أمر الشراء المرتبط غير موجود")

    total, status, number = row

    if status == VOUCHER_CANCELLED:
        raise ValueError(f"أمر الشراء {number} ملغى ولا يمكن الصرف عليه")

    paid = _money(conn.execute(
        """
        SELECT COALESCE(SUM(amount), 0) FROM payment_vouchers
        WHERE purchase_order_id = ?
          AND COALESCE(status, 'active') = 'active'
          AND (? IS NULL OR id != ?)
        """,
        (purchase_order_id, exclude_voucher_id, exclude_voucher_id)
    ).fetchone()[0])

    remaining = _money(total) - paid

    if remaining <= _EPS:
        raise ValueError(f"أمر الشراء {number} مسدد بالكامل")

    if amount > remaining + _EPS:
        raise ValueError(
            f"المبلغ ({_fmt(amount)}) أكبر من المتبقي على أمر الشراء "
            f"{number} ({_fmt(remaining)})."
        )


def _po_payment_summary(purchase_order_id):
    """إجمالي/مدفوع/متبقي أمر الشراء (لطباعة سند الصرف)."""

    conn = connect()

    try:
        row = conn.execute(
            """
            SELECT
                po.total, COALESCE(po.status, 'active'),
                COALESCE((
                    SELECT SUM(v.amount) FROM payment_vouchers v
                    WHERE v.purchase_order_id = po.id
                      AND COALESCE(v.status, 'active') = 'active'
                ), 0)
            FROM purchase_orders po WHERE po.id = ?
            """,
            (purchase_order_id,)
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return None

    total, status, paid = row

    return {
        "total": _money(total),
        "paid": _money(paid),
        "remaining": 0.0 if status == VOUCHER_CANCELLED
        else max(_money(total) - _money(paid), 0.0),
    }


def _insert_payment_voucher(cursor, payee, amount, date, method, reference,
                            notes, expense_id, category_id):

    number = _next_number(
        cursor, "payment_vouchers", "voucher_number", "PV"
    )

    cursor.execute(
        """
        INSERT INTO payment_vouchers (
            voucher_number, payee, expense_id, category_id, amount, date,
            payment_method, reference, notes, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')
        """,
        (
            number, payee, expense_id or None, category_id or None,
            amount, date, method, (reference or "").strip(),
            (notes or "").strip()
        )
    )

    return cursor.lastrowid


def _resolve_payee(conn, payee, expense_id):
    payee = (payee or "").strip()

    if not payee and expense_id:
        row = conn.execute(
            "SELECT supplier, title FROM expenses WHERE id = ?", (expense_id,)
        ).fetchone()

        if row:
            payee = (row[0] or row[1] or "").strip()

    if not payee:
        raise ValueError("اسم المستفيد مطلوب")

    return payee


def add_payment_voucher(payee, amount, date=None, payment_method="cash",
                        reference="", notes="", expense_id=None,
                        category_id=None):
    """إنشاء سند صرف. يرجع رقم السند (id)."""

    amount = _clean_amount(amount)
    date = _clean_date(date)
    method = _clean_method(payment_method)

    with db_connection() as conn:
        _validate_voucher(conn, expense_id, amount, category_id)
        payee = _resolve_payee(conn, payee, expense_id)

        return _insert_payment_voucher(
            conn.cursor(), payee, amount, date, method, reference, notes,
            expense_id, None if expense_id else category_id
        )


def update_payment_voucher(voucher_id, payee, amount, date=None,
                           payment_method="cash", reference="", notes="",
                           expense_id=None, category_id=None):

    amount = _clean_amount(amount)
    date = _clean_date(date)
    method = _clean_method(payment_method)

    with db_connection() as conn:
        row = conn.execute(
            "SELECT COALESCE(status, 'active'), purchase_order_id "
            "FROM payment_vouchers WHERE id = ?",
            (voucher_id,)
        ).fetchone()

        if not row:
            raise ValueError("السند غير موجود")

        if row[0] == VOUCHER_CANCELLED:
            raise ValueError("لا يمكن تعديل سند ملغى. أعد تفعيله أولاً.")

        purchase_order_id = row[1]

        if purchase_order_id:
            # سند مرتبط بأمر شراء: لا يُربط بمصروف، ولا يتجاوز المتبقي
            if expense_id:
                raise ValueError(
                    "هذا السند مرتبط بأمر شراء ولا يمكن ربطه بمصروف."
                )

            _validate_po_payment(
                conn, purchase_order_id, amount,
                exclude_voucher_id=voucher_id
            )

        _validate_voucher(
            conn, expense_id, amount, category_id,
            exclude_voucher_id=voucher_id
        )
        payee = _resolve_payee(conn, payee, expense_id)

        conn.execute(
            """
            UPDATE payment_vouchers
            SET payee=?, expense_id=?, category_id=?, amount=?, date=?,
                payment_method=?, reference=?, notes=?
            WHERE id=?
            """,
            (
                payee, expense_id or None,
                None if expense_id else (category_id or None),
                amount, date, method, (reference or "").strip(),
                (notes or "").strip(), voucher_id
            )
        )


def set_vouchers_status(voucher_ids, status):
    """إلغاء سندات الصرف أو إعادة تفعيلها."""

    if status not in VOUCHER_STATUSES:
        raise ValueError(f"حالة غير صالحة: {status}")

    ids = _as_id_list(voucher_ids)
    changed = 0

    with db_connection() as conn:
        for voucher_id in ids:
            row = conn.execute(
                "SELECT expense_id, category_id, amount, voucher_number, "
                "COALESCE(status, 'active'), purchase_order_id "
                "FROM payment_vouchers WHERE id = ?",
                (voucher_id,)
            ).fetchone()

            if not row or row[4] == status:
                continue

            expense_id, category_id, amount, number, _old, po_id = row

            if status == VOUCHER_ACTIVE:
                try:
                    _validate_po_payment(
                        conn, po_id, amount, exclude_voucher_id=voucher_id
                    )
                    _validate_voucher(
                        conn, expense_id, amount, category_id,
                        exclude_voucher_id=voucher_id
                    )
                except ValueError as e:
                    raise ValueError(
                        f"تعذّرت إعادة تفعيل السند {number}:\n{e}"
                    ) from None

            conn.execute(
                "UPDATE payment_vouchers SET status = ? WHERE id = ?",
                (status, voucher_id)
            )
            changed += 1

    return changed


def delete_payment_vouchers(voucher_ids):
    ids = _as_id_list(voucher_ids)

    with db_connection() as conn:
        cursor = conn.cursor()

        cursor.executemany(
            "DELETE FROM payment_vouchers WHERE id = ?",
            [(voucher_id,) for voucher_id in ids]
        )

        return cursor.rowcount


# ======================================================================
# اللوحة المالية
# ======================================================================
def _period_clause(column, start, end):
    clauses, params = [], []

    if start:
        clauses.append(f"{column} >= ?")
        params.append(start)

    if end:
        clauses.append(f"{column} <= ?")
        params.append(end)

    sql = (" AND " + " AND ".join(clauses)) if clauses else ""
    return sql, params


def _scalar(conn, sql, params=()):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row and row[0] is not None else 0


def get_finance_summary(start=None, end=None):
    """
    ملخص مالي للفترة [start, end] (نصوص YYYY-MM-DD، وأي طرف اختياري):

      sales          إجمالي المبيعات (الفواتير غير الملغاة)
      receipts       المقبوضات (سندات القبض الفعّالة)
      expenses       المصروفات (غير الملغاة)
      purchases      المشتريات (أوامر الشراء الفعّالة، بتاريخ الأمر)
      payments       المدفوعات (سندات الصرف الفعّالة)
      other_payments مدفوعات غير مرتبطة بمصروف
      net_profit     صافي الربح = المبيعات − المصروفات − المشتريات
      net_cash       صافي النقدية = المقبوضات النقدية − المدفوعات
                     (تُستثنى تسويات النقاط والقسائم والمقايضة)
      non_cash_receipts  مقبوضات بلا نقد فعلي (نقاط/قسائم/مقايضة)
      receivables    ذمم العملاء المستحقة (كل الفترات)
      payables       مصروفات مستحقة لم تُسدَّد (كل الفترات)
    """
    conn = connect()

    try:
        sql, params = _period_clause("date", start, end)

        sales = _money(_scalar(
            conn,
            "SELECT SUM(total) FROM invoices "
            "WHERE COALESCE(status, 'unpaid') != 'cancelled'" + sql,
            params
        ))
        invoices_count = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM invoices "
            "WHERE COALESCE(status, 'unpaid') != 'cancelled'" + sql,
            params
        ))

        receipts = _money(_scalar(
            conn,
            "SELECT SUM(amount) FROM receipts "
            "WHERE COALESCE(status, 'active') = 'active'" + sql,
            params
        ))
        receipts_count = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM receipts "
            "WHERE COALESCE(status, 'active') = 'active'" + sql,
            params
        ))

        # تسويات بلا نقد فعلي (نقاط/قسائم/مقايضة): تُسدِّد الفاتورة
        # لكنها لا تدخل صافي النقدية
        non_cash_receipts = _money(_scalar(
            conn,
            "SELECT SUM(amount) FROM receipts "
            "WHERE COALESCE(status, 'active') = 'active' "
            "AND payment_method IN ('points', 'voucher', 'barter')" + sql,
            params
        ))

        expenses = _money(_scalar(
            conn,
            "SELECT SUM(amount) FROM expenses "
            "WHERE COALESCE(status, 'active') = 'active'" + sql,
            params
        ))
        expenses_count = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM expenses "
            "WHERE COALESCE(status, 'active') = 'active'" + sql,
            params
        ))

        purchases = _money(_scalar(
            conn,
            "SELECT SUM(total) FROM purchase_orders "
            "WHERE COALESCE(status, 'active') = 'active'" + sql,
            params
        ))
        purchases_count = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM purchase_orders "
            "WHERE COALESCE(status, 'active') = 'active'" + sql,
            params
        ))

        payments = _money(_scalar(
            conn,
            "SELECT SUM(amount) FROM payment_vouchers "
            "WHERE COALESCE(status, 'active') = 'active'" + sql,
            params
        ))
        payments_count = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM payment_vouchers "
            "WHERE COALESCE(status, 'active') = 'active'" + sql,
            params
        ))
        other_payments = _money(_scalar(
            conn,
            "SELECT SUM(amount) FROM payment_vouchers "
            "WHERE COALESCE(status, 'active') = 'active' "
            "AND expense_id IS NULL" + sql,
            params
        ))

        # ذمم العملاء (كل الفواتير غير المسدّدة بغض النظر عن الفترة)
        receivables, receivables_count = 0.0, 0

        for total, status, flag, collected in conn.execute(
            """
            SELECT
                i.total, COALESCE(i.status, 'unpaid'),
                COALESCE(i.paid_by_receipts, 0),
                COALESCE((
                    SELECT SUM(r.amount) FROM receipts r
                    WHERE r.invoice_id = i.id
                      AND COALESCE(r.status, 'active') = 'active'
                ), 0)
            FROM invoices i
            """
        ).fetchall():
            remaining = _invoice_remaining(total, status, flag, collected)

            if remaining > _EPS:
                receivables += remaining
                receivables_count += 1

        # مستحقات الموردين (مصروفات لم تُسدَّد بعد)
        payables, payables_count = 0.0, 0

        for amount, paid in conn.execute(
            """
            SELECT
                e.amount,
                COALESCE((
                    SELECT SUM(v.amount) FROM payment_vouchers v
                    WHERE v.expense_id = e.id
                      AND COALESCE(v.status, 'active') = 'active'
                ), 0)
            FROM expenses e
            WHERE COALESCE(e.status, 'active') = 'active'
            """
        ).fetchall():
            remaining = _money(amount) - _money(paid)

            if remaining > _EPS:
                payables += remaining
                payables_count += 1
    finally:
        conn.close()

    return {
        "sales": sales,
        "invoices_count": invoices_count,
        "receipts": receipts,
        "receipts_count": receipts_count,
        "non_cash_receipts": non_cash_receipts,
        "expenses": expenses,
        "expenses_count": expenses_count,
        "purchases": purchases,
        "purchases_count": purchases_count,
        "payments": payments,
        "payments_count": payments_count,
        "other_payments": other_payments,
        "net_profit": _money(sales - expenses - purchases),
        "net_cash": _money(receipts - non_cash_receipts - payments),
        "receivables": _money(receivables),
        "receivables_count": receivables_count,
        "payables": _money(payables),
        "payables_count": payables_count,
    }


def get_monthly_series(year):
    """12 عنصراً (شهر 1..12): المبيعات والمقبوضات والمصروفات والمشتريات والمدفوعات."""

    year = str(int(year))

    series = [
        {
            "month": m, "sales": 0.0, "receipts": 0.0,
            "expenses": 0.0, "purchases": 0.0, "payments": 0.0,
        }
        for m in range(1, 13)
    ]

    queries = {
        "sales": (
            "SELECT CAST(substr(date, 6, 2) AS INTEGER), SUM(total) "
            "FROM invoices WHERE COALESCE(status, 'unpaid') != 'cancelled' "
            "AND substr(date, 1, 4) = ? GROUP BY 1"
        ),
        "receipts": (
            "SELECT CAST(substr(date, 6, 2) AS INTEGER), SUM(amount) "
            "FROM receipts WHERE COALESCE(status, 'active') = 'active' "
            "AND substr(date, 1, 4) = ? GROUP BY 1"
        ),
        "expenses": (
            "SELECT CAST(substr(date, 6, 2) AS INTEGER), SUM(amount) "
            "FROM expenses WHERE COALESCE(status, 'active') = 'active' "
            "AND substr(date, 1, 4) = ? GROUP BY 1"
        ),
        "purchases": (
            "SELECT CAST(substr(date, 6, 2) AS INTEGER), SUM(total) "
            "FROM purchase_orders WHERE COALESCE(status, 'active') = 'active' "
            "AND substr(date, 1, 4) = ? GROUP BY 1"
        ),
        "payments": (
            "SELECT CAST(substr(date, 6, 2) AS INTEGER), SUM(amount) "
            "FROM payment_vouchers WHERE COALESCE(status, 'active') = 'active' "
            "AND substr(date, 1, 4) = ? GROUP BY 1"
        ),
    }

    conn = connect()

    try:
        for key, sql in queries.items():
            for month, total in conn.execute(sql, (year,)).fetchall():
                if month and 1 <= month <= 12:
                    series[month - 1][key] = _money(total)
    finally:
        conn.close()

    return series


def get_expense_by_category(start=None, end=None):
    """[(اسم التصنيف, المجموع)] مرتبة تنازلياً."""

    sql, params = _period_clause("e.date", start, end)

    conn = connect()

    try:
        rows = conn.execute(
            "SELECT COALESCE(c.name, 'غير مصنف'), SUM(e.amount) "
            "FROM expenses e "
            "LEFT JOIN expense_categories c ON c.id = e.category_id "
            "WHERE COALESCE(e.status, 'active') = 'active'" + sql +
            " GROUP BY 1 ORDER BY 2 DESC",
            params
        ).fetchall()
    finally:
        conn.close()

    return [(name, _money(total)) for name, total in rows]


def get_top_debtors(limit=5):
    """العملاء الأكثر مديونية: [{client, count, remaining}]"""

    conn = connect()

    try:
        rows = conn.execute(
            """
            SELECT
                c.name, i.total, COALESCE(i.status, 'unpaid'),
                COALESCE(i.paid_by_receipts, 0),
                COALESCE((
                    SELECT SUM(r.amount) FROM receipts r
                    WHERE r.invoice_id = i.id
                      AND COALESCE(r.status, 'active') = 'active'
                ), 0)
            FROM invoices i
            JOIN clients c ON c.id = i.client_id
            """
        ).fetchall()
    finally:
        conn.close()

    debtors = {}

    for name, total, status, flag, collected in rows:
        remaining = _invoice_remaining(total, status, flag, collected)

        if remaining > _EPS:
            entry = debtors.setdefault(
                name, {"client": name, "count": 0, "remaining": 0.0}
            )
            entry["count"] += 1
            entry["remaining"] += remaining

    result = sorted(
        debtors.values(), key=lambda d: d["remaining"], reverse=True
    )

    for entry in result:
        entry["remaining"] = _money(entry["remaining"])

    return result[:limit]


def get_recent_transactions(limit=8):
    """آخر الحركات النقدية (قبض/صرف): [{kind, number, party, amount, date}]"""

    conn = connect()

    try:
        rows = conn.execute(
            """
            SELECT 'receipt', r.receipt_number, c.name, r.amount, r.date, r.id
            FROM receipts r
            LEFT JOIN clients c ON c.id = r.client_id
            WHERE COALESCE(r.status, 'active') = 'active'
            UNION ALL
            SELECT 'payment', v.voucher_number, v.payee, v.amount, v.date, v.id
            FROM payment_vouchers v
            WHERE COALESCE(v.status, 'active') = 'active'
            ORDER BY 5 DESC, 6 DESC
            LIMIT ?
            """,
            (limit,)
        ).fetchall()
    finally:
        conn.close()

    return [
        {
            "kind": kind, "number": number, "party": party or "-",
            "amount": _money(amount), "date": date,
        }
        for kind, number, party, amount, date, _id in rows
    ]


# ======================================================================
# 0.1.7 — إعدادات التطبيق (مثل آخر مستوى تكبير في المعاينة)
# ======================================================================
def _create_settings_table(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)


def get_setting(key, default=None):
    """يقرأ إعداداً محفوظاً. يرجع default عند عدم وجوده أو عند أي خطأ."""
    try:
        with db_connection() as conn:
            cursor = conn.cursor()
            _create_settings_table(cursor)
            cursor.execute(
                "SELECT value FROM app_settings WHERE key = ?", (key,)
            )
            row = cursor.fetchone()
        return row[0] if row else default
    except Exception:
        return default


def set_setting(key, value):
    """يحفظ إعداداً (نصاً). يرجع True عند النجاح."""
    try:
        with db_connection() as conn:
            cursor = conn.cursor()
            _create_settings_table(cursor)
            cursor.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
        return True
    except Exception:
        return False
