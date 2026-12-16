# ui/invoices_page.py

import os
import math
import customtkinter as ctk
import tkinter as tk
from tkinter import messagebox, ttk
from datetime import date, datetime

from pdf_generator import (
    generate_pdf,
    generate_temp_pdf
)

from database import (
    INVOICE_PAYMENT_METHODS,
    get_client,
    get_clients,
    get_clients_full,
    save_invoice,
    save_invoice_full,
    get_invoices,
    delete_invoice,
    get_invoice_by_id,
    get_invoice_items,
    get_invoice_items_full,
    get_invoice_info,
    get_product_for_sale,
    next_client_invoice_number,
    preview_invoice_number,
    add_client,
    update_invoice
)

from theme import ENTRY_STYLE, PRIMARY_BTN, BRAND_NAVY, BRAND_LIGHT, TABLE_GRID

from ui.components.client_dialogs import ClientFormDialog
from ui.components.barcode_dialog import open_barcode_scanner
from ui.components.client_picker import ClientPicker
from ui.components.invoice_payment_dialog import InvoicePaymentDialog
from ui.components.pdf_preview import PDFPreviewWindow
from ui.components.tables import (
    STYLE_NAME,
    configure_zebra,
    rtl_columns,
    setup_table_style,
    zebra_tag,
)

from ui.components.invoice_utils import (
    NumberParseError,
    calculate_invoice_totals,
    format_money,
    parse_number,
    round_money
)

PAYMENT_PLACEHOLDER = "اختر طريقة الدفع..."
_PAYMENT_CODE_BY_LABEL = {
    label: code for code, label in INVOICE_PAYMENT_METHODS.items()
}
_EPS = 0.005


class InvoicesPage(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent)
        
        self.app = app

        # توزيع الشاشة: Header + المحتوى + شريط الإجراءات السفلي
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=0, minsize=76)

        self.items = []
        self.edit_mode = False
        self.edit_invoice_id = None

        self.tax_percent_var = ctk.StringVar(value="0")
        self.discount_percent_var = ctk.StringVar(value="0")

        # الدفع والباركود (0.2.0)
        self.payment_state = None          # آخر دفع اعتُمد من نافذة الدفع
        self._payment_client_id = None     # العميل وقت اعتماد الدفع
        self.edit_collected = 0.0          # المحصّل على الفاتورة عند التعديل
        self.pending_barcode = ""          # باركود جديد بانتظار اسم الصنف
        self.payment_method_var = ctk.StringVar(value=PAYMENT_PLACEHOLDER)

        # محرر الخلية داخل جدول الأصناف
        self._cell_editor = None
        self._cell_editor_state = None

        # =========================
        # HEADER
        # =========================
        header = ctk.CTkFrame(
            self,
            fg_color="transparent"
        )
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(20, 10))

        ctk.CTkLabel(
            header,
            text="🧾 إنشاء الفواتير",
            font=("Cairo", 28, "bold"),
            text_color="#111827"
        ).pack(anchor="w")

        ctk.CTkLabel(
            header,
            text="بيانات الفاتورة، الأصناف (بالباركود أو يدوياً)، الخصم والضريبة، وطريقة الدفع",
            font=("Cairo", 14),
            text_color="#6b7280"
        ).pack(anchor="w")

        # إطار المحتوى 
        # ======================
        content_frame = ctk.CTkFrame(
            self,
            fg_color="transparent"
        )
        content_frame.grid(
            row=1,
            column=0,
            sticky="nsew",
            padx=15,
            pady=(0, 10)
        )

        content_frame.grid_columnconfigure(0, weight=1)

        content_frame.grid_columnconfigure(1, weight=2)

        content_frame.grid_rowconfigure(0, weight=1)

        left_panel = ctk.CTkScrollableFrame(content_frame)
        left_panel.grid(
            row=0,
            column=0,
            sticky="nsew",
            padx=(0,10)
        )

        right_panel = ctk.CTkFrame(
            content_frame
        )
        right_panel.grid(
            row=0,
            column=1,
            sticky="nsew"
        )

        # ======================
        # العملاء
        # ======================
        clients_frame = ctk.CTkFrame(left_panel)
        clients_frame.pack(fill="x", padx=10, pady=10)

        ctk.CTkLabel(
            clients_frame,
            text="👤 العميل"
        ).pack(anchor="w", padx=10)

        self.client_var = ctk.StringVar()

        clients = get_clients_full()

        self.client_map = {
            client["name"]: client["id"] for client in clients
        }

        # بحث ذكي (Autocomplete) بدل القائمة المنسدلة القديمة
        self.client_picker = ClientPicker(
            clients_frame,
            textvariable=self.client_var,
            on_change=self.on_client_changed,
            on_add_new=self.open_add_client_window,
            width=300,
            height=40,
        )
        self.client_picker.set_clients(clients)
        self.client_picker.pack(padx=10, pady=5, fill="x")

        # رصيد العميل المختار
        self.client_balance_label = ctk.CTkLabel(
            clients_frame,
            text="",
            font=("Cairo", 12, "bold"),
            text_color="#6b7280",
        )
        self.client_balance_label.pack(padx=10)

        ctk.CTkButton(
            clients_frame,
            text="➕ عميل جديد",
            command=self.open_add_client_window,
            **PRIMARY_BTN
        ).pack(pady=5)

        # ======================
        # بيانات الفاتورة (رقم الأمر، رقم فاتورة العميل، التاريخ)
        # ======================
        info_frame = ctk.CTkFrame(left_panel)
        info_frame.pack(fill="x", padx=10, pady=(0, 10))
        info_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            info_frame,
            text="📄 بيانات الفاتورة",
            font=("Cairo", 14, "bold")
        ).grid(row=0, column=0, sticky="w", padx=10, pady=(8, 2))

        self.invoice_number_label = ctk.CTkLabel(
            info_frame,
            text="",
            font=("Cairo", 13, "bold"),
            text_color=BRAND_NAVY
        )
        self.invoice_number_label.grid(
            row=1, column=0, sticky="w", padx=10, pady=2
        )

        ctk.CTkLabel(
            info_frame,
            text="رقم فاتورة العميل",
            font=("Cairo", 12),
            text_color="#374151"
        ).grid(row=2, column=0, sticky="w", padx=10, pady=(6, 0))

        self.client_invoice_no_entry = ctk.CTkEntry(
            info_frame,
            placeholder_text="رقم فاتورة العميل",
            **ENTRY_STYLE
        )
        self.client_invoice_no_entry.grid(
            row=3, column=0, sticky="ew", padx=10, pady=(0, 4)
        )

        ctk.CTkLabel(
            info_frame,
            text="التاريخ (YYYY-MM-DD)",
            font=("Cairo", 12),
            text_color="#374151"
        ).grid(row=4, column=0, sticky="w", padx=10, pady=(6, 0))

        self.date_entry = ctk.CTkEntry(info_frame, **ENTRY_STYLE)
        self.date_entry.grid(
            row=5, column=0, sticky="ew", padx=10, pady=(0, 10)
        )

        # =========================
        # TREEVIEW STYLE
        # =========================
        style = ttk.Style()

        style.theme_use("default")
        
        style.configure(
            "Treeview",
            rowheight=35,
            font=("Cairo", 12)
        )

        style.map(
            "Treeview",
            background=[("selected", "#2563eb")]
        )

        style.configure(
            "Treeview.Heading",
            font=("Cairo", 13, "bold")
        )

        # نمط جدول الفواتير الاحترافي (0.1.5)
        setup_table_style(self)

        form_frame = ctk.CTkFrame(left_panel)
        form_frame.pack(
            fill="x",
            padx=15,
            pady=10
        )

        form_frame.grid_columnconfigure(0, weight=1)
        form_frame.grid_columnconfigure(1, weight=1)

        # الباركود: اكتب/امسح الرقم ثم Enter (قارئ USB) أو استخدم الكاميرا
        self.barcode_entry = ctk.CTkEntry(
            form_frame,
            placeholder_text="🔎 الباركود (قارئ USB ثم Enter)",
            **ENTRY_STYLE
        )
        self.barcode_entry.grid(
            row=0, column=0, padx=5, pady=5, sticky="ew"
        )
        self.barcode_entry.bind("<Return>", self._on_barcode_enter)
        self.barcode_entry.bind("<KP_Enter>", self._on_barcode_enter)

        ctk.CTkButton(
            form_frame,
            text="📷 مسح بالكاميرا",
            command=self.scan_with_camera,
            fg_color="#f3f4f6",
            hover_color="#e5e7eb",
            height=45,
            corner_radius=10,
            font=("Cairo", 14, "bold"),
            text_color="#111827"
        ).grid(row=0, column=1, padx=5, pady=5, sticky="ew")

        self.scan_status = ctk.CTkLabel(
            form_frame,
            text="",
            font=("Cairo", 12, "bold"),
            text_color="#0f2a5c",
            wraplength=300,
            justify="right"
        )
        self.scan_status.grid(
            row=1, column=0, columnspan=2, padx=8, pady=(0, 2), sticky="ew"
        )

        # ======================
        # الخصم والضريبة والملاحظات
        # ======================
        settings_frame = ctk.CTkFrame(left_panel)
        settings_frame.pack(
            fill="x",
            padx=10,
            pady=(0, 10)
        )

        settings_frame.grid_columnconfigure(0, weight=1)
        settings_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            settings_frame,
            text="💰 الخصم والضريبة والملاحظات",
            font=("Cairo", 15, "bold")
        ).grid(
            row=0,
            column=0,
            columnspan=2,
            sticky="w",
            padx=10,
            pady=(10, 5)
        )

        self.discount_entry = ctk.CTkEntry(
            settings_frame,
            textvariable=self.discount_percent_var,
            placeholder_text="الخصم %",
            **ENTRY_STYLE
        )
        self.discount_entry.grid(
            row=1,
            column=0,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.tax_entry = ctk.CTkEntry(
            settings_frame,
            textvariable=self.tax_percent_var,
            placeholder_text="الضريبة %",
            **ENTRY_STYLE
        )
        self.tax_entry.grid(
            row=1,
            column=1,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.notes_entry = ctk.CTkEntry(
            settings_frame,
            placeholder_text="📝 ملاحظات الفاتورة - اختياري",
            height=45,
            corner_radius=10,
            font=("Cairo", 14)
        )
        self.notes_entry.grid(
            row=2,
            column=0,
            columnspan=2,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.discount_percent_var.trace_add(
            "write",
            lambda *args: self.refresh_invoice_summary()
        )

        self.tax_percent_var.trace_add(
            "write",
            lambda *args: self.refresh_invoice_summary()
        )

        # ======================
        # الدفع
        # ======================
        payment_frame = ctk.CTkFrame(left_panel)
        payment_frame.pack(fill="x", padx=10, pady=(0, 14))
        payment_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            payment_frame,
            text="💸 الدفع",
            font=("Cairo", 15, "bold")
        ).grid(row=0, column=0, sticky="w", padx=10, pady=(10, 4))

        # --- وضع الإنشاء: قائمة الطرق + ملخص الدفع + أزرار ---
        self.payment_menu = ctk.CTkOptionMenu(
            payment_frame,
            values=list(INVOICE_PAYMENT_METHODS.values()),
            variable=self.payment_method_var,
            command=self.on_payment_method_selected,
            height=40,
            font=("Cairo", 13),
            dropdown_font=("Cairo", 13)
        )
        self.payment_menu.grid(
            row=1, column=0, sticky="ew", padx=10, pady=5
        )

        self.payment_summary_label = ctk.CTkLabel(
            payment_frame,
            text="",
            font=("Cairo", 12, "bold"),
            text_color="#6b7280",
            wraplength=300,
            justify="right"
        )
        self.payment_summary_label.grid(
            row=2, column=0, sticky="ew", padx=10, pady=(0, 4)
        )

        self.payment_buttons = ctk.CTkFrame(
            payment_frame, fg_color="transparent"
        )
        self.payment_buttons.grid(
            row=3, column=0, sticky="ew", padx=10, pady=(0, 10)
        )
        self.payment_buttons.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(
            self.payment_buttons,
            text="✏ تعديل الدفع",
            command=self.reopen_payment_dialog,
            fg_color="#f3f4f6",
            hover_color="#e5e7eb",
            height=36,
            corner_radius=8,
            font=("Cairo", 13, "bold"),
            text_color="#111827"
        ).grid(row=0, column=0, padx=(0, 4), sticky="ew")

        ctk.CTkButton(
            self.payment_buttons,
            text="✖ مسح الدفع",
            command=self.clear_payment,
            fg_color="#fee2e2",
            hover_color="#fecaca",
            height=36,
            corner_radius=8,
            font=("Cairo", 13, "bold"),
            text_color="#b91c1c"
        ).grid(row=0, column=1, padx=(4, 0), sticky="ew")

        # --- وضع التعديل: عرض المحصّل فقط ---
        self.payment_edit_label = ctk.CTkLabel(
            payment_frame,
            text="",
            font=("Cairo", 12),
            text_color="#374151",
            wraplength=300,
            justify="right"
        )
        self.payment_edit_label.grid(
            row=4, column=0, sticky="ew", padx=10, pady=(0, 10)
        )
        self.payment_edit_label.grid_remove()

        # ======================
        # إدخال صنف
        # ======================
        self.item_name = ctk.CTkEntry(
            form_frame,
            placeholder_text="اسم الصنف",
            **ENTRY_STYLE
        )
        self.item_name.grid(
            row=2,
            column=0,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.item_desc = ctk.CTkEntry(
            form_frame,
            placeholder_text="الوصف",
            **ENTRY_STYLE
        )
        self.item_desc.grid(
            row=2,
            column=1,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.qty = ctk.CTkEntry(
            form_frame,
            placeholder_text="الكمية",
            **ENTRY_STYLE
        )
        self.qty.grid(
            row=3,
            column=0,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.price = ctk.CTkEntry(
            form_frame,
            placeholder_text="السعر",
            **ENTRY_STYLE
        )
        self.price.grid(
            row=3,
            column=1,
            padx=5,
            pady=5,
            sticky="ew"
        )

        # Enter في أي حقل: ينتقل للحقل التالي، وعند اكتمال البيانات يضيف الصنف
        for index, entry in enumerate(
            (self.item_name, self.item_desc, self.qty, self.price)
        ):
            entry.bind(
                "<Return>",
                lambda e, i=index: self.on_item_form_enter(i)
            )
            entry.bind(
                "<KP_Enter>",
                lambda e, i=index: self.on_item_form_enter(i)
            )

        ctk.CTkButton(
            form_frame,
            text="➕ إضافة صنف",
            command=self.add_item,
            **PRIMARY_BTN
        ).grid(
            row=4,
            column=0,
            columnspan=2,
            pady=15
        )

        # ======================
        # جدول الأصناف
        # ======================
        ctk.CTkLabel(
            right_panel,
            text="📋 الأصناف المضافة",
            font=("Cairo", 18, "bold")
        ).pack(
            anchor="w",
            padx=15, 
            pady=(10,5)
        )

        # شريط أدوات الأصناف
        items_toolbar = ctk.CTkFrame(
            right_panel,
            fg_color="transparent"
        )
        items_toolbar.pack(
            fill="x",
            padx=10,
            pady=(0, 5)
        )

        ctk.CTkLabel(
            items_toolbar,
            text="Double Click أو F2 للتعديل",
            font=("Cairo", 12),
            text_color="#6b7280"
        ).pack(
            side="left",
            padx=5
        )

        ctk.CTkButton(
            items_toolbar,
            text="✏️ تعديل",
            width=85,
            height=32,
            corner_radius=8,
            font=("Cairo", 12, "bold"),
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=self.edit_selected_item
        ).pack(
            side="right",
            padx=3
        )

        ctk.CTkButton(
            items_toolbar,
            text="🗑 حذف",
            width=85,
            height=32,
            corner_radius=8,
            font=("Cairo", 12, "bold"),
            fg_color="#dc2626",
            hover_color="#b91c1c",
            command=self.delete_selected_item
        ).pack(
            side="right",
            padx=3
        )

        # ======================
        # ملخص الفاتورة 
        # ======================
        totals_frame = ctk.CTkFrame(
            right_panel,
            fg_color="transparent"
        )
        totals_frame.pack(
            side="bottom",
            fill="x",
            padx=10,
            pady=(5, 10)
        )

        for column in range(6):
            totals_frame.grid_columnconfigure(
                column,
                weight=1
            )

        self.subtotal_label = ctk.CTkLabel(
            totals_frame,
            text="المجموع: 0.00 ₪",
            font=("Cairo", 13, "bold"),
            justify="right"
        )
        self.subtotal_label.grid(
            row=0,
            column=0,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.discount_label = ctk.CTkLabel(
            totals_frame,
            text="الخصم: 0.00 ₪",
            font=("Cairo", 13, "bold"),
            justify="right"
        )
        self.discount_label.grid(
            row=0,
            column=1,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.tax_label = ctk.CTkLabel(
            totals_frame,
            text="الضريبة: 0.00 ₪",
            font=("Cairo", 13, "bold"),
            justify="right"
        )
        self.tax_label.grid(
            row=0,
            column=2,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.total_label = ctk.CTkLabel(
            totals_frame,
            text="الإجمالي: 0.00 ₪",
            font=("Cairo", 16, "bold"),
            text_color="#2563eb",
            justify="right"
        )
        self.total_label.grid(
            row=0,
            column=3,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.paid_label = ctk.CTkLabel(
            totals_frame,
            text="المدفوع: 0.00 ₪",
            font=("Cairo", 13, "bold"),
            text_color="#15803d",
            justify="right"
        )
        self.paid_label.grid(
            row=0,
            column=4,
            padx=5,
            pady=5,
            sticky="ew"
        )

        self.remaining_label = ctk.CTkLabel(
            totals_frame,
            text="المتبقي: 0.00 ₪",
            font=("Cairo", 16, "bold"),
            text_color="#b91c1c",
            justify="right"
        )
        self.remaining_label.grid(
            row=0,
            column=5,
            padx=5,
            pady=5,
            sticky="ew"
        )
        
        # حاوية الجدول مع Scrollbar
        items_container = ctk.CTkFrame(right_panel)
        items_container.pack(
            fill="both",
            expand=True,
            padx=10,
            pady=(0, 5)
        )

        items_container.grid_rowconfigure(0, weight=1)
        items_container.grid_columnconfigure(0, weight=1)

        self.items_table = ttk.Treeview(
            items_container,
            style=STYLE_NAME,
            columns=(
                "name",
                "barcode",
                "desc",
                "qty",
                "price",
                "total",
                "no"
            ),
            # ترتيب عربي: # ثم الصنف ثم الباركود ... وأخيراً الإجمالي (من اليمين)
            displaycolumns=rtl_columns(
                "no", "name", "barcode", "desc", "qty", "price", "total"
            ),
            show="headings",
            height=10,
            selectmode="extended"
        )

        configure_zebra(self.items_table)

        self.items_table.grid(
            row=0,
            column=0,
            sticky="nsew"
        )

        self.items_scroll = ttk.Scrollbar(
            items_container,
            orient="vertical",
            style="Invoice.Vertical.TScrollbar",
            command=self.items_table.yview
        )
        self.items_scroll.grid(
            row=0,
            column=1,
            sticky="ns"
        )

        self.items_table.configure(
            yscrollcommand=self.items_scroll.set
        )

        # ======================
        # رؤوس وأعمدة الجدول (محاذاة: نص يمين، أرقام يمين، ترقيم وسط)
        # ======================
        column_setup = (
            # id,     العنوان,      العرض, المحاذاة, stretch
            ("no",    "#",          50,  "center", False),
            ("name",  "الصنف",      170, "e",      True),
            ("barcode", "الباركود",  115, "center", False),
            ("desc",  "الوصف",      190, "e",      True),
            ("qty",   "الكمية",      85, "center", False),
            ("price", "السعر",      110, "e",      False),
            ("total", "الإجمالي",   130, "e",      False),
        )

        for column_id, title, width, anchor, stretch in column_setup:
            self.items_table.heading(
                column_id,
                text=title,
                anchor=anchor if anchor != "e" else "center"
            )
            self.items_table.column(
                column_id,
                width=width,
                minwidth=50,
                anchor=anchor,
                stretch=stretch
            )

        # تعديل الصنف مباشرة داخل الجدول
        # ======================
        self.items_table.bind("<Double-1>", self.on_item_double_click)
        self.items_table.bind("<F2>", self.on_item_f2)
        self.items_table.bind("<Delete>", self.delete_selected_item)
        self.items_table.bind("<MouseWheel>", self.on_items_table_scroll, add="+")

        # شريط معلومات أسفل الجدول (عدد الأصناف + مجموع الكميات)
        self.items_footer = ctk.CTkFrame(
            right_panel,
            fg_color=BRAND_LIGHT,
            corner_radius=8,
            height=34
        )
        self.items_footer.pack(
            fill="x",
            padx=10,
            pady=(0, 8)
        )

        self.items_footer_label = ctk.CTkLabel(
            self.items_footer,
            text="عدد الأصناف: 0   |   مجموع الكميات: 0",
            font=("Cairo", 13, "bold"),
            text_color=BRAND_NAVY
        )
        self.items_footer_label.pack(
            side="right",
            padx=15,
            pady=4
        )

        ctk.CTkLabel(
            self.items_footer,
            text="نقر مزدوج على أي خلية للتعديل  •  Tab للانتقال  •  Delete للحذف",
            font=("Cairo", 11),
            text_color="#64748b"
        ).pack(
            side="left",
            padx=15,
            pady=4
        )

        # ======================
        # شريط الأزرار السفلي الثابت
        # ======================
        SECONDARY_BTN = {
            "fg_color": "#f3f4f6",
            "hover_color": "#e5e7eb",
            "height": 45,
            "corner_radius": 10,
            "font": ("Cairo", 14, "bold"),
            "text_color": "#111827"
        }

        actions_bar = ctk.CTkFrame(
            self,
            fg_color="#ffffff",
            corner_radius=0,
            border_width=1,
            border_color="#e5e7eb",
            height=76
        )
        actions_bar.grid(
            row=2,
            column=0,
            sticky="ew"
        )
        actions_bar.grid_propagate(False)

        actions_inner = ctk.CTkFrame(
            actions_bar,
            fg_color="transparent"
        )
        actions_inner.pack(
            side="right",
            padx=15,
            pady=15
        )

        self.save_btn = ctk.CTkButton(
            actions_inner,
            text="💾 حفظ الفاتورة",
            width=165,
            command=self.save_invoice,
            **PRIMARY_BTN
        )
        self.save_btn.pack(
            side="right",
            padx=5
        )

        ctk.CTkButton(
            actions_inner,
            text="👁️ معاينة",
            width=135,
            command=self.preview_invoice,
            **SECONDARY_BTN
        ).pack(
            side="right",
            padx=5
        )

        self.print_btn = ctk.CTkButton(
            actions_inner,
            text="🖨️ طباعة",
            width=135,
            command=self.preview_and_print,
            **SECONDARY_BTN
        )
        self.print_btn.pack(
            side="right",
            padx=5
        )

        self.cancel_edit_btn = ctk.CTkButton(
            actions_inner,
            text="✖ إلغاء التعديل",
            width=150,
            height=45,
            corner_radius=10,
            font=("Cairo", 14, "bold"),
            fg_color="#6b7280",
            hover_color="#4b5563",
            command=self.cancel_edit
        )
        self.cancel_edit_btn.pack(
            side="left",
            padx=5
        )

        # زر إلغاء التعديل مخفي افتراضياً
        self.cancel_edit_btn.pack_forget()

        self._reset_info_card()
        self._apply_payment_mode()

        self.after_idle(self.refresh_invoice_summary)

    # ======================
    # Enter داخل حقول إدخال الصنف
    # ======================
    def on_item_form_enter(self, index):

        fields = [self.item_name, self.item_desc, self.qty, self.price]
        required = [self.item_name, self.qty, self.price]

        # الحقول الإلزامية (الاسم والكمية والسعر) معبأة → أضف الصنف
        if all(field.get().strip() for field in required):

            count_before = len(self.items)

            self.add_item()

            # بعد نجاح الإضافة نعود لحقل الاسم لإدخال الصنف التالي
            if len(self.items) > count_before:
                self.item_name.focus_set()

            return "break"

        # وإلا ننتقل إلى الحقل التالي (ومن السعر إلى أول حقل إلزامي فارغ)
        if index < len(fields) - 1:
            target = fields[index + 1]
        else:
            target = next(
                field for field in required
                if not field.get().strip()
            )

        target.focus_set()

        return "break"
    
    # ======================
    # إضافة صنف
    # ======================
    def add_item(self):
        try:
            name = self.item_name.get().strip()
            desc = self.item_desc.get().strip()

            if not name:
                raise NumberParseError("يرجى إدخال اسم الصنف")

            qty = parse_number(
                self.qty.get(),
                "الكمية",
                positive=True
            )

            price = parse_number(
                self.price.get(),
                "السعر",
                allow_zero=True
            )

            total = round_money(qty * price)

            self.items.append({
                "name": name,
                "desc": desc,
                "qty": qty,
                "price": price,
                "total": total,
                "barcode": (
                    self.pending_barcode or self.barcode_entry.get().strip()
                )
            })

            self.clear_inputs()
            self.refresh_items()

        except NumberParseError as error:
            messagebox.showerror("خطأ", str(error))

    # ======================
    # تحديث جدول الأصناف
    # ======================
    def refresh_items(self):
        # إغلاق محرر الخلية إن كان مفتوحاً
        self._destroy_cell_editor()

        # تنظيف الجدول 
        for row in self.items_table.get_children():
            self.items_table.delete(row)

        total = 0

        for index, item in enumerate(self.items):

            # iid = موضع الصنف في القائمة self.items
            self.items_table.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    item["name"],
                    item.get("barcode", ""),
                    item["desc"],
                    format_money(item["qty"], symbol=False),
                    format_money(item["price"], symbol=False),
                    format_money(item["total"], symbol=False),
                    index + 1
                ),
                tags=(zebra_tag(index),)
            )
            total += item["total"]

        # شريط المعلومات تحت الجدول
        if hasattr(self, "items_footer_label"):
            total_qty = sum(float(item.get("qty") or 0) for item in self.items)
            qty_text = (
                str(int(total_qty)) if total_qty.is_integer() else f"{total_qty:g}"
            )
            self.items_footer_label.configure(
                text=f"عدد الأصناف: {len(self.items)}   |   مجموع الكميات: {qty_text}"
            )

        self.after_idle(self.refresh_invoice_summary)

    # ======================
    # قراءة الخصم والضريبة والملاحظات وحساب الإجمالي النهائي
    # ======================
    def get_invoice_summary(self, show_errors=False):

        if not hasattr(self, "notes_entry"):
            return None

        try:
            discount_text = self.discount_percent_var.get().strip()
            tax_text = self.tax_percent_var.get().strip()

            discount_percent = (
                0 if not discount_text
                else parse_number(discount_text, "نسبة الخصم")
            )

            tax_percent = (
                0 if not tax_text
                else parse_number(tax_text, "نسبة الضريبة")
            )

            notes = self.notes_entry.get().strip()

            return calculate_invoice_totals(
                self.items,
                discount_percent=discount_percent,
                tax_percent=tax_percent
            ) | {"notes": notes}

        except NumberParseError as error:
            if show_errors:
                messagebox.showerror("خطأ", str(error))
            return None


    # ======================
    # تحديث ملخص الفاتورة عند تغيير الأصناف أو الخصم أو الضريبة.
    # ======================
    def refresh_invoice_summary(self):
        """تحديث ملخص الفاتورة المعروض في الشاشة."""

        # لا نحدث الواجهة قبل اكتمال بناء العناصر
        if not hasattr(self, "total_label"):
            return

        if not hasattr(self, "notes_entry"):
            return

        try:
            summary = self.get_invoice_summary(show_errors=False)
        except Exception:
            summary = None

        def update_label(attribute_name, text):
            """تحديث أي Label موجود فقط، حتى لا تتوقف الدالة بسبب عنصر ناقص."""
            if hasattr(self, attribute_name):
                getattr(self, attribute_name).configure(text=text)

        if summary is None:
            update_label("subtotal_label", "المجموع: —")
            update_label("discount_label", "الخصم: —")
            update_label("tax_label", "الضريبة: —")
            update_label("total_label", "الإجمالي: —")
            update_label("paid_label", "المدفوع: —")
            update_label("remaining_label", "المتبقي: —")
            return

        update_label(
            "subtotal_label",
            f"المجموع: {format_money(summary['subtotal'])}"
        )

        update_label(
            "discount_label",
            f"الخصم: {format_money(summary['discount_amount'])}"
        )

        update_label(
            "tax_label",
            f"الضريبة: {format_money(summary['tax_amount'])}"
        )

        update_label(
            "total_label",
            f"الإجمالي: {format_money(summary['total'])}"
        )

        paid = self._current_paid()
        remaining = max(round_money(summary["total"] - paid), 0.0)

        update_label("paid_label", f"المدفوع: {format_money(paid)}")
        update_label("remaining_label", f"المتبقي: {format_money(remaining)}")

        self._refresh_payment_summary(summary["total"], paid)


    # ======================
    # تفريغ الخصم والضريبة والملاحظات.
    # ======================
    def reset_invoice_extras(self):

        self.discount_percent_var.set("0")
        self.tax_percent_var.set("0")

        self.notes_entry.delete(0, "end")
        self.refresh_invoice_summary()


    # ======================
    # تعديل الأصناف داخل الجدول (Inline Edit)
    # ======================
    # الأعمدة القابلة للتعديل بالترتيب (الإجمالي يُحسب تلقائياً)
    EDITABLE_COLUMNS = ("name", "barcode", "desc", "qty", "price")
    ALL_COLUMNS = ("name", "barcode", "desc", "qty", "price", "total")

    def on_item_double_click(self, event):
        """نقر مزدوج على خلية → فتح محرر فوقها."""
        if self.items_table.identify_region(event.x, event.y) != "cell":
            return

        row_id = self.items_table.identify_row(event.y)
        col_index = int(self.items_table.identify_column(event.x)[1:]) - 1

        if not row_id or col_index < 0:
            return

        # ترتيب الأعمدة المعروضة (وليس ترتيب التعريف)
        display = self.items_table.cget("displaycolumns")
        column = display[col_index]

        # عمود الإجمالي للقراءة فقط
        if column not in self.EDITABLE_COLUMNS:
            return "break"

        self._start_cell_edit(row_id, column)
        return "break"

    def on_item_f2(self, event=None):
        """F2 → تعديل أول خلية في الصنف المحدد."""
        selected = self.items_table.selection()

        if selected:
            self._start_cell_edit(selected[0], self.EDITABLE_COLUMNS[0])

        return "break"

    def _on_items_scroll(self, *args):
        # حفظ التعديل المفتوح قبل تحريك الجدول بشريط التمرير
        self._finish_cell_edit(commit=True)
        self.items_table.yview(*args)

    def on_items_table_scroll(self, event=None):
        # عند التمرير يتغير موضع الصفوف، فنحفظ التعديل ونغلق المحرر
        self._finish_cell_edit(commit=True)

    def _start_cell_edit(self, row_id, column):
        # حفظ أي تعديل مفتوح قبل فتح خلية جديدة
        if not self._finish_cell_edit(commit=True):
            return

        # تأكد أن الصف ظاهر في الجدول (عند وجود تمرير)
        self.items_table.see(row_id)
        self.items_table.update_idletasks()

        bbox = self.items_table.bbox(row_id, column)

        if not bbox:
            return

        x, y, width, height = bbox
        index = int(row_id)
        current_value = self.items[index].get(column, "")

        if current_value is None:
            current_value = ""

        self.items_table.selection_set(row_id)
        self.items_table.focus(row_id)

        editor = tk.Entry(
            self.items_table,
            font=("Cairo", 12),
            justify="center",
            relief="solid",
            bd=1,
            highlightthickness=2,
            highlightcolor="#2563eb",
            highlightbackground="#2563eb"
        )
        editor.insert(0, str(current_value))
        editor.select_range(0, "end")
        editor.place(x=x, y=y, width=width, height=height)
        editor.focus_set()

        self._cell_editor = editor
        self._cell_editor_state = {"index": index, "column": column}

        editor.bind("<Return>", lambda e: self._on_editor_enter())
        editor.bind("<KP_Enter>", lambda e: self._on_editor_enter())
        editor.bind("<Escape>", lambda e: self._on_editor_escape())
        editor.bind("<Tab>", lambda e: self._on_editor_tab(forward=True))
        editor.bind("<ISO_Left_Tab>", lambda e: self._on_editor_tab(forward=False))
        editor.bind("<Shift-Tab>", lambda e: self._on_editor_tab(forward=False))
        editor.bind("<FocusOut>", lambda e: self._on_editor_focus_out())

    def _on_editor_enter(self):
        self._finish_cell_edit(commit=True, show_error=True)
        return "break"

    def _on_editor_escape(self):
        self._finish_cell_edit(commit=False)
        return "break"

    def _on_editor_focus_out(self):
        # عند فقدان التركيز: نحفظ إن كانت القيمة صحيحة، وإلا نتراجع بصمت
        if self._cell_editor is not None:
            self._finish_cell_edit(commit=True)

    def _on_editor_tab(self, forward=True):
        """Tab / Shift+Tab → الانتقال للخلية القابلة للتعديل التالية/السابقة."""
        state = self._cell_editor_state

        if not state:
            return "break"

        index = state["index"]
        pos = self.EDITABLE_COLUMNS.index(state["column"])
        pos += 1 if forward else -1

        if not self._finish_cell_edit(commit=True, show_error=True):
            return "break"

        if 0 <= pos < len(self.EDITABLE_COLUMNS):
            self._start_cell_edit(str(index), self.EDITABLE_COLUMNS[pos])

        return "break"

    def _validate_cell_value(self, column, text):
        """يرجع (القيمة المحوّلة، رسالة الخطأ). رسالة الخطأ None إن كانت القيمة صحيحة."""
        text = text.strip()

        if column == "name":
            if not text:
                return None, "اسم الصنف لا يمكن أن يكون فارغاً"
            return text, None

        if column in ("desc", "barcode"):
            return text, None

        if column == "qty":
            try:
                return parse_number(text, "الكمية", positive=True), None
            except NumberParseError as error:
                return None, str(error)

        if column == "price":
            try:
                return parse_number(text, "السعر"), None
            except NumberParseError as error:
                return None, str(error)

        return None, "عمود غير قابل للتعديل"

    def _finish_cell_edit(self, commit=True, show_error=False):
        """
        إنهاء التعديل الجاري.
        يرجع True إذا أُغلق المحرر (أو لم يكن مفتوحاً)،
        و False إذا بقي مفتوحاً بسبب قيمة غير صحيحة.
        """
        editor = self._cell_editor
        state = self._cell_editor_state

        if editor is None or state is None:
            return True

        if not commit:
            self._destroy_cell_editor()
            return True

        index = state["index"]
        column = state["column"]

        value, error = self._validate_cell_value(column, editor.get())

        if error:
            if show_error:
                # نُبقي المحرر مفتوحاً ونلوّنه بالأحمر ليصحح المستخدم القيمة
                editor.configure(
                    bg="#fee2e2",
                    highlightcolor="#dc2626",
                    highlightbackground="#dc2626"
                )
                self.bell()
                return False

            # فقدان تركيز مع قيمة غير صحيحة → تراجع عن التعديل
            self._destroy_cell_editor()
            return True

        # تطبيق القيمة وإعادة حساب إجمالي الصنف
        item = self.items[index]
        item[column] = value
        item["total"] = round_money(item["qty"] * item["price"])

        self._destroy_cell_editor()
        self.refresh_items()

        # إبقاء الصف محدداً بعد التحديث
        row_id = str(index)
        if self.items_table.exists(row_id):
            self.items_table.selection_set(row_id)
            self.items_table.focus(row_id)

        return True

    def _destroy_cell_editor(self):
        editor = self._cell_editor

        # نصفّر الحالة أولاً حتى لا يعيد FocusOut استدعاء الإنهاء
        self._cell_editor = None
        self._cell_editor_state = None

        if editor is not None:
            try:
                editor.destroy()
            except tk.TclError:
                pass

    def remove_item(self, index):
        self.items.pop(index)
        self.refresh_items()

    # ======================
    # فتح تعديل أول خلية في الصنف المحدد
    # ======================
    def edit_selected_item(self, event=None):

        selected = self.items_table.selection()

        if not selected:
            messagebox.showwarning(
                "تنبيه",
                "يرجى تحديد صنف أولاً"
            )
            return "break"

        # حفظ أي محرر مفتوح قبل فتح محرر جديد
        if not self._finish_cell_edit(
            commit=True,
            show_error=True
        ):
            return "break"

        row_id = selected[0]

        if self.items_table.exists(row_id):
            self._start_cell_edit(
                row_id,
                self.EDITABLE_COLUMNS[0]
            )

        return "break"

    # ======================
    # حذف الأصناف المحددة من الجدول
    # ======================
    def delete_selected_item(self, event=None):
        selected = self.items_table.selection()

        if not selected:
            messagebox.showwarning(
                "تنبيه",
                "يرجى تحديد صنف أولاً"
            )
            return "break"

        count = len(selected)

        if count == 1:
            index = int(selected[0])
            name = self.items[index]["name"]
            question = f"هل تريد حذف الصنف \"{name}\"؟"
        else:
            question = f"هل تريد حذف {count} أصناف محددة؟"

        if not messagebox.askyesno("تأكيد الحذف", question):
            return "break"

        # الحذف من الأكبر إلى الأصغر حتى لا تتغير مواضع الأصناف المتبقية
        for iid in sorted(selected, key=int, reverse=True):
            self.remove_item(int(iid))

        return "break"
    
    # ======================
    # بيانات الفاتورة (رقم الأمر · رقم فاتورة العميل · التاريخ)
    # ======================
    def _reset_info_card(self):
        """وضع الإنشاء: رقم الأمر القادم، رقم فاتورة العميل المقترح، تاريخ اليوم."""

        self.invoice_number_label.configure(
            text=f"رقم أمر الفاتورة:  {preview_invoice_number()}  (تلقائي)"
        )

        self.client_invoice_no_entry.delete(0, "end")
        self.client_invoice_no_entry.insert(0, next_client_invoice_number())

        self.date_entry.delete(0, "end")
        self.date_entry.insert(0, date.today().isoformat())

    def _read_date(self):
        text = self.date_entry.get().strip()

        try:
            datetime.strptime(text, "%Y-%m-%d")
        except ValueError:
            raise ValueError(
                "صيغة التاريخ غير صحيحة. استخدم YYYY-MM-DD مثل 2026-10-29"
            ) from None

        return text

    # ======================
    # الباركود
    # ======================
    def _set_scan_status(self, text, ok=True):
        self.scan_status.configure(
            text=text,
            text_color="#15803d" if ok else "#b91c1c"
        )

    def _on_barcode_enter(self, _event=None):
        code = self.barcode_entry.get().strip()
        self.barcode_entry.delete(0, "end")

        if code:
            self.handle_barcode(code)

        return "break"

    def scan_with_camera(self):
        open_barcode_scanner(self, self.handle_barcode, continuous=True)

    def handle_barcode(self, code):
        """
        يعالج باركوداً (من القارئ أو الكاميرا) ويرجع رسالة الحالة:
          - صنف موجود في الفاتورة       → كميته + 1
          - صنف معروف وله سعر بيع سابق → يُضاف بكمية 1 وآخر سعر بيع
          - صنف معروف بلا سعر بيع      → يُعبَّأ اسمه ويُطلب سعر البيع
          - باركود جديد                  → تُدخل اسم الصنف وسعره ثم «إضافة صنف»
        """
        code = str(code or "").strip()

        if not code:
            return ""

        for item in self.items:
            if item.get("barcode") == code:
                item["qty"] = float(item["qty"]) + 1
                item["total"] = round_money(item["qty"] * item["price"])
                self.refresh_items()

                message = (
                    f"✔ {item['name']} — الكمية "
                    f"{format_money(item['qty'], symbol=False)}"
                )
                self._set_scan_status(message)
                return message

        product = get_product_for_sale(code)

        if product and float(product["sale_price"] or 0) > 0:
            price = float(product["sale_price"])

            self.items.append({
                "name": product["name"],
                "desc": product["desc"],
                "qty": 1.0,
                "price": price,
                "total": round_money(price),
                "barcode": code,
            })
            self.refresh_items()

            message = f"✔ أُضيف: {product['name']} — {format_money(price)}"
            self._set_scan_status(message)
            return message

        # باركود يحتاج إكمال البيانات (سعر البيع و/أو الاسم)
        self.pending_barcode = code
        self.barcode_entry.delete(0, "end")
        self.barcode_entry.insert(0, code)

        if product:
            self.item_name.delete(0, "end")
            self.item_name.insert(0, product["name"])
            self.item_desc.delete(0, "end")
            self.item_desc.insert(0, product["desc"])

            if not self.qty.get().strip():
                self.qty.insert(0, "1")

            self.price.focus_set()

            message = f"🏷 {product['name']} — أدخل سعر البيع ثم «إضافة صنف»"

            if float(product["purchase_price"] or 0) > 0:
                message += (
                    f"  (آخر سعر شراء: "
                    f"{format_money(product['purchase_price'])})"
                )

            self._set_scan_status(message)
            return message

        self.item_name.focus_set()

        message = f"🆕 باركود جديد {code} — أدخل اسم الصنف وسعره ثم «إضافة صنف»"
        self._set_scan_status(message)
        return message

    # ======================
    # الدفع
    # ======================
    def _apply_payment_mode(self):
        """وضع الإنشاء: قائمة الدفع. وضع التعديل: عرض المحصّل فقط."""

        if self.edit_mode:
            self.payment_menu.grid_remove()
            self.payment_summary_label.grid_remove()
            self.payment_buttons.grid_remove()

            self.payment_edit_label.configure(
                text=(
                    f"المدفوع حتى الآن:  {format_money(self.edit_collected)}\n"
                    "لتسجيل دفعة جديدة استخدم «سند قبض» من قائمة "
                    "الفواتير المحفوظة."
                )
            )
            self.payment_edit_label.grid()
        else:
            self.payment_edit_label.grid_remove()
            self.payment_menu.grid()
            self.payment_summary_label.grid()
            self.payment_buttons.grid()

    def _current_paid(self):
        if self.edit_mode:
            return round_money(self.edit_collected or 0)

        if self.payment_state:
            return round_money(self.payment_state.get("paid") or 0)

        return 0.0

    def _restore_payment_menu(self):
        if self.payment_state:
            self.payment_method_var.set(
                INVOICE_PAYMENT_METHODS.get(
                    self.payment_state["method"], PAYMENT_PLACEHOLDER
                )
            )
        else:
            self.payment_method_var.set(PAYMENT_PLACEHOLDER)

    def _refresh_payment_summary(self, total, paid):
        if self.edit_mode or not hasattr(self, "payment_summary_label"):
            return

        state = self.payment_state

        if not state:
            self.payment_summary_label.configure(
                text="لم تُحدَّد طريقة دفع — يُسجَّل كامل المبلغ "
                     "على حساب العميل.",
                text_color="#6b7280"
            )
            return

        remaining = round_money(total - paid)

        if remaining < -_EPS:
            self.payment_summary_label.configure(
                text=f"⚠ المبلغ المدفوع ({format_money(paid)}) أكبر من "
                     "إجمالي الفاتورة — عدّل الدفع أو امسحه.",
                text_color="#b91c1c"
            )
            return

        label = INVOICE_PAYMENT_METHODS.get(state["method"], state["method"])
        text = (
            f"{label}\nالمدفوع: {format_money(paid)}   •   "
            f"المتبقي على حساب العميل: {format_money(max(remaining, 0))}"
        )

        if state.get("details"):
            text += f"\n{state['details']}"

        self.payment_summary_label.configure(
            text=text,
            text_color="#15803d" if remaining <= _EPS else "#b45309"
        )

    def on_payment_method_selected(self, label):
        """اختيار طريقة من القائمة يفتح نافذة الدفع (المبلغ المدفوع والمتبقي)."""

        code = _PAYMENT_CODE_BY_LABEL.get(label)

        if not code or self.edit_mode:
            self._restore_payment_menu()
            return

        self._open_payment_dialog(code)

    def reopen_payment_dialog(self):
        if not self.payment_state:
            messagebox.showinfo(
                "الدفع", "اختر طريقة الدفع من القائمة أولاً"
            )
            return

        self._open_payment_dialog(self.payment_state["method"])

    def _open_payment_dialog(self, code):
        if not self.items:
            messagebox.showwarning(
                "تنبيه", "أضف أصنافاً للفاتورة أولاً ليُحسب المتبقي"
            )
            self._restore_payment_menu()
            return

        summary = self.get_invoice_summary(show_errors=True)

        if summary is None:
            self._restore_payment_menu()
            return

        client_id = self.client_picker.client_id()

        if code == "store_credit" and not client_id:
            messagebox.showwarning(
                "تنبيه", "اختر العميل أولاً لاستخدام رصيده المحفوظ"
            )
            self._restore_payment_menu()
            return

        InvoicePaymentDialog(
            self,
            code,
            summary["total"],
            client_id=client_id,
            initial=self.payment_state,
            on_done=self._payment_done,
            on_cancel=self._restore_payment_menu,
        )

    def _payment_done(self, state):
        self.payment_state = state
        self._payment_client_id = self.client_picker.client_id()
        self._restore_payment_menu()
        self.refresh_invoice_summary()

    def clear_payment(self):
        self.payment_state = None
        self._payment_client_id = None
        self.payment_method_var.set(PAYMENT_PLACEHOLDER)
        self.refresh_invoice_summary()

    def _drop_stale_store_credit(self):
        """رصيد المتجر يخص عميلاً بعينه: عند تغيير العميل يُمسح هذا الدفع."""

        state = self.payment_state

        if not state or self.edit_mode:
            return

        uses_credit = any(
            line["method"] == "store_credit" for line in state["lines"]
        )

        if uses_credit and self.client_picker.client_id() != \
                self._payment_client_id:
            self.clear_payment()

    # ======================
    # معاينة الفاتورة
    # ======================
    def _temp_pdf(self):
        """PDF مؤقت بنفس التصميم النهائي، أو None عند نقص البيانات."""

        if not self.items:
            messagebox.showwarning(
                "تنبيه",
                "لا توجد أصناف للمعاينة"
            )
            return None

        summary = self.get_invoice_summary(show_errors=True)

        if summary is None:
            return None

        try:
            invoice_date = self._read_date()
        except ValueError as error:
            messagebox.showerror("خطأ", str(error))
            return None

        return generate_temp_pdf(
            self.client_var.get(),
            self.items,
            summary,
            invoice_date=invoice_date,
            client_invoice_no=self.client_invoice_no_entry.get().strip()
        )

    def preview_invoice(self):

        pdf_path = self._temp_pdf()

        if pdf_path:
            PDFPreviewWindow(self, pdf_path)

    # ======================
    # حفظ فاتورة جديدة أو تحديث فاتورة
    # ======================
    def save_invoice(self):

        if not self.items:
            messagebox.showwarning(
                "تنبيه",
                "لا توجد أصناف في الفاتورة"
            )
            return

        client_id = self.client_picker.client_id()

        if not client_id:
            messagebox.showerror(
                "خطأ",
                "يرجى اختيار عميل صحيح"
            )
            return

        summary = self.get_invoice_summary(show_errors=True)

        if summary is None:
            return

        try:
            invoice_date = self._read_date()
        except ValueError as error:
            messagebox.showerror("خطأ", str(error))
            return

        client_invoice_no = self.client_invoice_no_entry.get().strip()
        state = None if self.edit_invoice_id is not None else self.payment_state

        if state and state["paid"] > summary["total"] + _EPS:
            messagebox.showerror(
                "خطأ",
                f"المبلغ المدفوع ({format_money(state['paid'])}) أكبر من "
                f"إجمالي الفاتورة ({format_money(summary['total'])}).\n"
                "عدّل الدفع أو امسحه."
            )
            return

        try:
            # تعديل فاتورة موجودة
            if self.edit_invoice_id is not None:

                update_invoice(
                    self.edit_invoice_id,
                    client_id,
                    self.items,
                    tax_percent=summary["tax_percent"],
                    discount_percent=summary["discount_percent"],
                    notes=summary["notes"],
                    client_invoice_no=client_invoice_no,
                    date=invoice_date
                )

                message = "تم تعديل الفاتورة بنجاح"

            # إنشاء فاتورة جديدة (والدفعات تُسجَّل معها في معاملة واحدة)
            else:

                result = save_invoice_full(
                    client_id,
                    invoice_date,
                    self.items,
                    tax_percent=summary["tax_percent"],
                    discount_percent=summary["discount_percent"],
                    notes=summary["notes"],
                    client_invoice_no=client_invoice_no,
                    payment_method=state["method"] if state else "",
                    payment_details=state["details"] if state else "",
                    payments=state["lines"] if state else []
                )

                message = f"تم حفظ الفاتورة {result['invoice_number']} بنجاح"

                if result["paid"] > _EPS:
                    message += (
                        f"\nالمدفوع: {format_money(result['paid'])} "
                        "(سُجّل بسند قبض)"
                    )

                remaining = round_money(summary["total"] - result["paid"])

                if remaining > _EPS:
                    message += (
                        "\nالمتبقي على حساب العميل: "
                        f"{format_money(remaining)}"
                    )

        except ValueError as error:
            messagebox.showerror("خطأ", str(error))
            return

        except Exception as e:
            messagebox.showerror(
                "خطأ",
                f"تعذر حفظ الفاتورة:\n{e}"
            )
            return

        # إعادة الصفحة إلى وضع الإنشاء الطبيعي
        self.items = []
        self.edit_mode = False
        self.edit_invoice_id = None
        self.edit_collected = 0.0

        self.save_btn.configure(
            text="💾 حفظ الفاتورة"
        )

        self.set_cancel_button_visible(False)
        self.refresh_items()
        self.clear_inputs()
        self.client_var.set("")
        self.reset_invoice_extras()

        self.payment_state = None
        self._payment_client_id = None
        self.payment_method_var.set(PAYMENT_PLACEHOLDER)
        self._apply_payment_mode()
        self._reset_info_card()
        self.refresh_invoice_summary()

        messagebox.showinfo("تم", message)

        # تحديث صفحة الفواتير المحفوظة إن كانت موجودة
        saved_page = self.app.pages.get("saved_invoices")

        if saved_page and saved_page.winfo_exists():
            saved_page.load_invoices()

    # ======================
    # تعديل فاتورة محفوظة
    # ======================
    def edit_invoice(self, invoice_id):

        # جلب بيانات الفاتورة
        invoice_info = get_invoice_info(invoice_id)

        if not invoice_info:
            messagebox.showerror(
                "خطأ",
                "تعذر العثور على الفاتورة"
            )
            return

        invoice_number = invoice_info["invoice_number"]
        client_name = invoice_info["client"]

        # تفعيل وضع التعديل
        self.edit_mode = True
        self.edit_invoice_id = invoice_id

        # المحصّل حتى الآن (للعرض فقط)
        record = next(
            (inv for inv in get_invoices() if inv["id"] == invoice_id),
            None
        )
        self.edit_collected = float(record["collected"]) if record else 0.0

        self.payment_state = None
        self._payment_client_id = None
        self.payment_method_var.set(PAYMENT_PLACEHOLDER)
        self._apply_payment_mode()

        # بيانات الفاتورة
        self.invoice_number_label.configure(
            text=f"رقم أمر الفاتورة:  {invoice_number}"
        )

        self.client_invoice_no_entry.delete(0, "end")
        self.client_invoice_no_entry.insert(
            0, invoice_info.get("client_invoice_no") or ""
        )

        self.date_entry.delete(0, "end")
        self.date_entry.insert(0, invoice_info.get("date") or "")

        # تحديد العميل
        self.client_var.set(client_name)
        self.discount_percent_var.set(
            str(invoice_info.get("discount_percent") or 0)
        )

        self.tax_percent_var.set(
            str(invoice_info.get("tax_percent") or 0)
        )

        self.notes_entry.delete(0, "end")
        self.notes_entry.insert(
            0,
            invoice_info.get("notes") or ""
        )

        # تحديث قائمة الأصناف في الذاكرة (مع الباركود)
        self.items = get_invoice_items_full(invoice_id)

        # عرض الأصناف وتحديث الإجمالي
        self.refresh_items()

        # تغيير نص زر الحفظ
        self.save_btn.configure(
            text="💾 حفظ التعديلات"
        )

        messagebox.showinfo(
            "تعديل",
            f"أنت الآن تعدل الفاتورة رقم {invoice_number}"
        )

        self.set_cancel_button_visible(True)

    # ======================
    # نسخ فاتورة محفوظة كفاتورة جديدة
    # ======================
    def copy_invoice(self, invoice_id):

        invoice_info = get_invoice_info(invoice_id)

        if not invoice_info:
            messagebox.showerror(
                "خطأ",
                "تعذر العثور على الفاتورة"
            )
            return

        invoice_number = invoice_info["invoice_number"]
        client_name = invoice_info["client"] or ""

        # وضع الإنشاء (فاتورة جديدة وليس تعديلاً)
        self.edit_mode = False
        self.edit_invoice_id = None
        self.edit_collected = 0.0

        self.payment_state = None
        self._payment_client_id = None
        self.payment_method_var.set(PAYMENT_PLACEHOLDER)
        self._apply_payment_mode()
        self._reset_info_card()

        self.discount_percent_var.set(
            str(invoice_info.get("discount_percent") or 0)
        )

        self.tax_percent_var.set(
            str(invoice_info.get("tax_percent") or 0)
        )

        self.notes_entry.delete(0, "end")
        self.notes_entry.insert(
            0,
            invoice_info.get("notes") or ""
        )

        self.save_btn.configure(
            text="💾 حفظ الفاتورة"
        )

        self.set_cancel_button_visible(False)

        # نسخ العميل والأصناف
        self.client_var.set(client_name)
        self.items = get_invoice_items_full(invoice_id)

        self.refresh_items()
        self.clear_inputs()

        messagebox.showinfo(
            "نسخ",
            f"تم نسخ بيانات الفاتورة رقم {invoice_number}\n"
            "عدّل ما تريد ثم اضغط \"حفظ الفاتورة\" لإنشاء فاتورة جديدة"
        )

    # ======================
    # إظهار أو إخفاء زر إلغاء التعديل في الشريط السفلي
    # ======================
    def set_cancel_button_visible(self, visible):

        if visible:
            self.cancel_edit_btn.pack(
                side="left",
                padx=5
            )
        else:
            self.cancel_edit_btn.pack_forget()

    # ======================
    # إلغاء تعديل الفاتورة والعودة للقائمة
    # ======================
    def cancel_edit(self):

        if not self.edit_mode:
            return

        confirm = messagebox.askyesno(
            "إلغاء التعديل",
            "هل تريد إلغاء تعديل الفاتورة؟\n"
            "لن تُحفظ أي تغييرات أجريتها."
        )

        if not confirm:
            return

        # العودة لصفحة الفواتير المحفوظة (تُبنى الصفحة من جديد)
        self.app.show_saved_invoices()

    # ======================
    # معاينة قبل حفظ الفاتورة الحالية
    # ======================
    def preview_and_print(self):

        pdf_path = self._temp_pdf()

        if not pdf_path:
            return

        # فتح الملف
        os.startfile(pdf_path)

    # ======================
    # طباعة مباشرة
    # ======================
    def print_invoice(self, invoice_id):

        # الفاتورة قاموس (وليست قائمة) → نجلبها مباشرة بالمعرّف
        target = get_invoice_info(invoice_id)

        if not target:
            messagebox.showerror(
                "خطأ",
                "لم يتم العثور على الفاتورة"
            )
            return

        invoice_number = target["invoice_number"]
        client_name = target["client"] or "غير محدد"

        items = get_invoice_items(invoice_id)

        file_name = generate_pdf(
            invoice_id,
            invoice_number,
            items,
            client_name,
            invoice_date=target["date"],
            subtotal=target["subtotal"],
            discount_percent=target["discount_percent"],
            discount_amount=target["discount_amount"],
            tax_percent=target["tax_percent"],
            tax_amount=target["tax_amount"],
            total=target["total"],
            notes=target["notes"],
            status=target["status"],
            client_invoice_no=target.get("client_invoice_no", "")
        )

        try:

            os.startfile(file_name, "print")

        except Exception:

            messagebox.showerror(
                "خطأ",
                "تعذر بدء الطباعة"
            )

    # ======================
    # نافذة إضافة عميل (الاسم، الهاتف، البريد، العنوان، ملاحظات)
    # ======================
    def open_add_client_window(self, name=""):

        ClientFormDialog(
            self,
            on_done=self.after_client_added,
            name=name if isinstance(name, str) else "",
        )

    def after_client_added(self, client_id):

        client = get_client(client_id)

        # تحديث العملاء واختيار العميل الجديد تلقائياً
        self.refresh_clients_list()

        if client:
            self.client_var.set(client["name"])

        messagebox.showinfo(
            "تم",
            "تم إضافة العميل بنجاح"
        )

    # ======================
    # تحديث قائمة العملاء
    # ======================
    def refresh_clients_list(self):

        clients = get_clients_full()

        self.client_map = {
            client["name"]: client["id"] for client in clients
        }

        self.client_picker.set_clients(clients)
        self.on_client_changed(self.client_picker.client())

    # ======================
    # عند تغيّر العميل المختار: عرض رصيده
    # ======================
    def on_client_changed(self, client):

        self._drop_stale_store_credit()

        if not client:
            self.client_balance_label.configure(text="")
            return

        balance = float(client.get("balance") or 0)
        state = client.get("balance_state", "zero")

        if state == "zero":
            text, color = "الرصيد: مسدّد ✔", "#15803d"
        elif state == "debit":
            text = f"الرصيد: عليه {format_money(abs(balance))}"
            color = "#b91c1c"
        else:
            text = f"الرصيد: له {format_money(abs(balance))}"
            color = "#15803d"

        self.client_balance_label.configure(text=text, text_color=color)

    # ======================
    # تنظيف الحقول
    # ======================
    def clear_inputs(self):
        self.item_name.delete(0, "end")
        self.item_desc.delete(0, "end")
        self.qty.delete(0, "end")
        self.price.delete(0, "end")
        self.barcode_entry.delete(0, "end")
        self.pending_barcode = ""
        self.scan_status.configure(text="")
        
