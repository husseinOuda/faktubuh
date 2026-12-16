# ui/components/invoice_payment_dialog.py
"""
نافذة الدفع في شاشة إنشاء الفاتورة.

تُفتح عند اختيار أي طريقة دفع، وتطلب «المبلغ المدفوع» وتحسب المتبقي الذي
يبقى على حساب العميل. تُرجع للصفحة حالة جاهزة للحفظ:

    {
      "method":  رمز الطريقة المختارة (للفاتورة),
      "lines":   [{"method", "amount", "reference"}]   # تُصدَر لها سندات قبض,
      "details": نص يُحفظ مع الفاتورة (أقساط، شروط، شركة شحن ...),
      "paid":    مجموع المدفوع,
    }

الخيارات المؤجلة (آجل، تقسيط، عند الاستلام، خصم مباشر) لا تُحصَّل فوراً؛
وما يُدفع منها (دفعة مقدّمة) يُسجَّل بوسيلة دفع فعلية يختارها المستخدم.
"""

import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from database import (
    DEFERRED_METHODS,
    INVOICE_PAYMENT_METHODS,
    RECEIPT_PAYMENT_METHODS,
    get_client_store_credit,
)
from theme import BRAND_LIGHT, BRAND_NAVY, PRIMARY_BTN
from ui.components.invoice_utils import (
    NumberParseError,
    format_money,
    parse_number,
    round_money,
)

_EPS = 0.005
_LABEL_FONT = ("Cairo", 13, "bold")
_ENTRY_FONT = ("Cairo", 14)

STORE_CREDIT = "store_credit"

# تلميحات حقل «المرجع / التفاصيل» حسب الطريقة
REFERENCE_HINTS = {
    "cash": "ملاحظة (اختياري)",
    "bank": "رقم الحوالة / المرجع البنكي",
    "wallet": "اسم المحفظة / رقم العملية",
    "card": "آخر 4 أرقام / رقم العملية",
    "cheque": "رقم الشيك واسم البنك",
    "crypto": "العملة وعنوان المحفظة / رقم المعاملة (TX)",
    "credit": "شروط السداد (مثال: خلال 30 يوماً)",
    "installment": "ملاحظات الأقساط (اختياري)",
    "points": "عدد النقاط المستخدمة",
    "voucher": "كود القسيمة / الهدية",
    STORE_CREDIT: "",
    "cod": "شركة الشحن / رقم الشحنة",
    "direct_debit": "رقم التفويض / الحساب البنكي",
    "barter": "وصف السلع أو الخدمات المتبادلة",
    "gateway": "اسم البوابة / رقم العملية",
    "other": "تفاصيل (اختياري)",
}

# شرح قصير يظهر أعلى النافذة
METHOD_HELP = {
    "credit": "بيع بالأجل (حساب مفتوح): يبقى المتبقي على حساب العميل. "
              "إن استلمت دفعة مقدّمة فأدخلها أدناه.",
    "installment": "تقسيط يختلف عن الآجل التقليدي: يُقسَّم المتبقي على عدد "
                   "أقساط. أدخل الدفعة المقدّمة (إن وُجدت) وعدد الأقساط.",
    "points": "الدفع برصيد النقاط المكتسبة من مشتريات سابقة. "
              "أدخل قيمة النقاط المستخدمة بالعملة.",
    "voucher": "الدفع بكود خصم مدفوع مسبقاً أو رصيد هدية.",
    STORE_CREDIT: "استخدام مبالغ محفوظة في حساب العميل "
                  "(دفعات مقدّمة ومبالغ مستردة من فواتير سابقة).",
    "cod": "المبلغ في عهدة شركة الشحن ويبقى مستحقاً على الحساب حتى يُحصَّل.",
    "direct_debit": "تفويض مسبق بسحب القيمة من حساب العميل البنكي؛ "
                    "يبقى مستحقاً حتى السحب.",
    "barter": "تبادل سلع أو خدمات دون حركة مالية مباشرة. "
              "أدخل قيمة ما جرى تبادله.",
    "mixed": "ادمج أكثر من وسيلة في فاتورة واحدة "
             "(مثل جزء نقداً والباقي بالبطاقة أو المحفظة).",
    "gateway": "الدفع عبر بوابة دفع إلكترونية: اكتب اسم البوابة ورقم العملية.",
}


def _money_text(value):
    return f"{round_money(value):.2f}"


class InvoicePaymentDialog(ctk.CTkToplevel):

    def __init__(self, parent, method, total, client_id=None, initial=None,
                 on_done=None, on_cancel=None):
        super().__init__(parent)

        self._parent = parent
        self.method = method
        self.total = round_money(total)
        self.client_id = client_id
        self.on_done = on_done
        self.on_cancel = on_cancel
        self._finished = False
        self.rows = []

        self.is_mixed = method == "mixed"
        self.is_deferred = method in DEFERRED_METHODS
        self.is_store_credit = method == STORE_CREDIT

        self.credit_available = (
            get_client_store_credit(client_id)
            if client_id and (self.is_store_credit or self.is_mixed) else 0.0
        )

        initial = initial if (initial and initial.get("method") == method) \
            else None

        self.width = 700 if self.is_mixed else 560

        label = INVOICE_PAYMENT_METHODS.get(method, method)
        self.title(f"💳 الدفع — {label}")
        self.resizable(False, False)
        self.configure(fg_color="#f8fafc")

        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=24, pady=(16, 6))
        self.body.grid_columnconfigure(0, weight=1)

        self._row = 0
        self._build_header(label)

        if self.is_mixed:
            self._build_mixed(initial)
        else:
            self._build_single(initial)

        self._build_summary()
        self._build_footer()

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda e: self._cancel())

        self._recalc()
        self._fit(center=True)
        self.after(150, self._make_modal)

    # ======================
    # البناء
    # ======================
    def _grid(self, widget, **kwargs):
        kwargs.setdefault("sticky", "ew")
        widget.grid(row=self._row, column=0, **kwargs)
        self._row += 1

    def _label(self, text):
        self._grid(
            ctk.CTkLabel(
                self.body, text=text, font=_LABEL_FONT,
                text_color="#374151", anchor="e",
            ),
            pady=(8, 2),
        )

    def _build_header(self, label):
        self._grid(
            ctk.CTkLabel(
                self.body, text=f"💳 {label}",
                font=("Cairo", 20, "bold"), text_color="#111827", anchor="e",
            ),
            pady=(0, 2),
        )

        help_text = METHOD_HELP.get(self.method)

        if help_text:
            self._grid(
                ctk.CTkLabel(
                    self.body, text=help_text, font=("Cairo", 12),
                    text_color="#6b7280", anchor="e", justify="right",
                    wraplength=self.width - 60,
                ),
                pady=(0, 6),
            )

        total_box = ctk.CTkFrame(
            self.body, fg_color=BRAND_LIGHT, corner_radius=8
        )
        self._grid(total_box, pady=(2, 4))

        ctk.CTkLabel(
            total_box,
            text=f"إجمالي الفاتورة:  {format_money(self.total)}",
            font=("Cairo", 15, "bold"), text_color=BRAND_NAVY,
        ).pack(padx=12, pady=6)

    # ---- طريقة واحدة ----
    def _build_single(self, initial):
        first = (initial or {}).get("lines") or []
        first_line = first[0] if first else {}

        if self.is_store_credit:
            self._build_credit_banner()

        if self.is_deferred:
            self._label("طريقة سداد المبلغ المدفوع (إن وُجد)")

            default_method = first_line.get("method", "cash")
            self.sub_method_var = ctk.StringVar(
                value=RECEIPT_PAYMENT_METHODS.get(
                    default_method, RECEIPT_PAYMENT_METHODS["cash"]
                )
            )
            self._grid(
                ctk.CTkOptionMenu(
                    self.body,
                    values=list(RECEIPT_PAYMENT_METHODS.values()),
                    variable=self.sub_method_var, height=38,
                    font=("Cairo", 13), dropdown_font=("Cairo", 13),
                ),
            )

        self._label("المبلغ المدفوع")

        if first_line:
            amount_text = _money_text(first_line["amount"])
        elif self.is_deferred:
            amount_text = "0"
        elif self.is_store_credit:
            amount_text = _money_text(min(self.total, self.credit_available))
        else:
            amount_text = _money_text(self.total)

        self.amount_var = ctk.StringVar(value=amount_text)
        self.amount_var.trace_add("write", lambda *a: self._recalc())

        self.amount_entry = ctk.CTkEntry(
            self.body, textvariable=self.amount_var, height=42,
            corner_radius=10, font=_ENTRY_FONT, justify="right",
        )
        self._grid(self.amount_entry)

        if self.method == "installment":
            self._label("عدد الأقساط")
            self.installments_var = ctk.StringVar(
                value=str((initial or {}).get("installments") or 3)
            )
            self.installments_var.trace_add("write", lambda *a: self._recalc())
            self._grid(
                ctk.CTkEntry(
                    self.body, textvariable=self.installments_var, height=42,
                    corner_radius=10, font=_ENTRY_FONT, justify="right",
                )
            )

        hint = REFERENCE_HINTS.get(self.method, "")

        if hint:
            self._label(hint)
            self.reference_entry = ctk.CTkEntry(
                self.body, height=42, corner_radius=10, font=_ENTRY_FONT,
                justify="right",
            )
            self._grid(self.reference_entry)

            reference = first_line.get("reference") or (
                (initial or {}).get("reference", "")
            )

            if reference:
                self.reference_entry.insert(0, reference)
        else:
            self.reference_entry = None

        self.amount_entry.after(250, self._focus_amount)

    def _focus_amount(self):
        try:
            self.amount_entry.focus_set()
            self.amount_entry.select_range(0, "end")
        except (tk.TclError, AttributeError):
            pass

    def _build_credit_banner(self):
        color = "#15803d" if self.credit_available > _EPS else "#b91c1c"
        text = (
            f"رصيد المتجر المتاح للعميل:  {format_money(self.credit_available)}"
            if self.credit_available > _EPS
            else "لا يوجد رصيد محفوظ لهذا العميل."
        )

        self._grid(
            ctk.CTkLabel(
                self.body, text=text, font=("Cairo", 14, "bold"),
                text_color=color, anchor="e",
            ),
            pady=(2, 2),
        )

    # ---- الدفع المختلط ----
    def _build_mixed(self, initial):
        if self.credit_available > _EPS:
            self._build_credit_banner()

        head = ctk.CTkFrame(self.body, fg_color="transparent")
        self._grid(head, pady=(8, 0))
        head.grid_columnconfigure(2, weight=1)

        for column, text in ((0, ""), (1, "المبلغ"), (2, "المرجع / التفاصيل"),
                             (3, "الوسيلة")):
            ctk.CTkLabel(
                head, text=text, font=("Cairo", 12, "bold"),
                text_color="#6b7280",
            ).grid(row=0, column=column, padx=4)

        self.rows_frame = ctk.CTkFrame(self.body, fg_color="transparent")
        self._grid(self.rows_frame)
        self.rows_frame.grid_columnconfigure(0, weight=1)

        lines = (initial or {}).get("lines") or []

        if lines:
            for line in lines:
                self._add_row(
                    line["method"], _money_text(line["amount"]),
                    line.get("reference", ""),
                )
        else:
            self._add_row("cash", "", "")
            self._add_row("card", "", "")

        self._grid(
            ctk.CTkButton(
                self.body, text="➕ إضافة وسيلة دفع", height=36,
                corner_radius=8, font=("Cairo", 13, "bold"),
                fg_color="#f3f4f6", hover_color="#e5e7eb",
                text_color="#111827", command=lambda: self._add_row(),
            ),
            pady=(6, 2),
        )

    def _mixed_choices(self):
        choices = list(RECEIPT_PAYMENT_METHODS.values())

        if self.credit_available > _EPS:
            choices.append(INVOICE_PAYMENT_METHODS[STORE_CREDIT])

        return choices

    def _add_row(self, method="cash", amount="", reference=""):
        label_by_code = {**RECEIPT_PAYMENT_METHODS,
                         STORE_CREDIT: INVOICE_PAYMENT_METHODS[STORE_CREDIT]}

        frame = ctk.CTkFrame(self.rows_frame, fg_color="transparent")
        frame.pack(fill="x", pady=3)
        frame.grid_columnconfigure(2, weight=1)

        amount_var = ctk.StringVar(value=amount)
        amount_var.trace_add("write", lambda *a: self._recalc())

        row = {
            "frame": frame,
            "method_var": ctk.StringVar(
                value=label_by_code.get(method, RECEIPT_PAYMENT_METHODS["cash"])
            ),
            "amount_var": amount_var,
        }

        remove = ctk.CTkButton(
            frame, text="✖", width=34, height=36, corner_radius=8,
            font=("Cairo", 13, "bold"), fg_color="#fee2e2",
            hover_color="#fecaca", text_color="#b91c1c",
            command=lambda: self._remove_row(row),
        )
        remove.grid(row=0, column=0, padx=(0, 4))

        ctk.CTkEntry(
            frame, textvariable=amount_var, width=100, height=36,
            corner_radius=8, font=_ENTRY_FONT, justify="right",
            placeholder_text="0.00",
        ).grid(row=0, column=1, padx=4)

        row["reference_entry"] = ctk.CTkEntry(
            frame, height=36, corner_radius=8, font=("Cairo", 13),
            justify="right", placeholder_text="مرجع (اختياري)",
        )
        row["reference_entry"].grid(row=0, column=2, padx=4, sticky="ew")

        if reference:
            row["reference_entry"].insert(0, reference)

        ctk.CTkOptionMenu(
            frame, values=self._mixed_choices(), variable=row["method_var"],
            width=200, height=36, dynamic_resizing=False,
            font=("Cairo", 12), dropdown_font=("Cairo", 13),
        ).grid(row=0, column=3, padx=(4, 0))

        self.rows.append(row)

        if hasattr(self, "paid_label"):
            self._recalc()
            self._fit()

    def _remove_row(self, row):
        if len(self.rows) <= 1:
            return

        self.rows.remove(row)
        row["frame"].destroy()
        self._recalc()
        self._fit()

    # ---- الملخص والأزرار ----
    def _build_summary(self):
        box = ctk.CTkFrame(
            self.body, fg_color="#ffffff", corner_radius=10,
            border_width=1, border_color="#e5e7eb",
        )
        self._grid(box, pady=(12, 4))
        box.grid_columnconfigure((0, 1), weight=1)

        self.remaining_label = ctk.CTkLabel(
            box, text="", font=("Cairo", 15, "bold"), text_color="#b91c1c",
        )
        self.remaining_label.grid(row=0, column=0, padx=10, pady=(8, 2))

        self.paid_label = ctk.CTkLabel(
            box, text="", font=("Cairo", 15, "bold"), text_color="#15803d",
        )
        self.paid_label.grid(row=0, column=1, padx=10, pady=(8, 2))

        self.note_label = ctk.CTkLabel(
            box, text="", font=("Cairo", 12), text_color="#6b7280",
            wraplength=self.width - 80, justify="right",
        )
        self.note_label.grid(
            row=1, column=0, columnspan=2, padx=10, pady=(0, 8)
        )

    def _build_footer(self):
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=24, pady=(4, 16))
        footer.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(
            footer, text="✔ اعتماد الدفع", command=self._confirm,
            **PRIMARY_BTN,
        ).grid(row=0, column=0, padx=(0, 6), sticky="ew")

        ctk.CTkButton(
            footer, text="إلغاء", command=self._cancel,
            fg_color="#6b7280", hover_color="#4b5563", height=45,
            corner_radius=10, font=("Cairo", 14, "bold"),
        ).grid(row=0, column=1, padx=(6, 0), sticky="ew")

        self.bind("<Return>", lambda e: self._confirm())

    # ======================
    # الحساب
    # ======================
    def _safe_amount(self, text):
        text = str(text or "").strip()

        if not text:
            return 0.0, None

        try:
            return parse_number(text, "المبلغ المدفوع"), None
        except NumberParseError as error:
            return 0.0, str(error)

    def _paid_now(self):
        """(مجموع المدفوع، رسالة خطأ إن وُجد مبلغ غير صالح)."""

        if self.is_mixed:
            paid, error = 0.0, None

            for row in self.rows:
                amount, row_error = self._safe_amount(row["amount_var"].get())
                paid += amount
                error = error or row_error

            return round_money(paid), error

        amount, error = self._safe_amount(self.amount_var.get())
        return round_money(amount), error

    def _recalc(self):
        if not hasattr(self, "paid_label"):
            return

        paid, error = self._paid_now()
        remaining = round_money(self.total - paid)

        self.paid_label.configure(text=f"المدفوع: {format_money(paid)}")

        notes = []

        if error:
            self.remaining_label.configure(
                text="المتبقي: —", text_color="#b91c1c"
            )
            self.note_label.configure(text=error, text_color="#b91c1c")
            return

        if remaining < -_EPS:
            self.remaining_label.configure(
                text=f"المتبقي: {format_money(0)}", text_color="#b91c1c"
            )
            self.note_label.configure(
                text=f"المبلغ المدفوع أكبر من إجمالي الفاتورة بـ "
                     f"{format_money(-remaining)}",
                text_color="#b91c1c",
            )
            return

        self.remaining_label.configure(
            text=f"المتبقي: {format_money(remaining)}",
            text_color="#b91c1c" if remaining > _EPS else "#15803d",
        )

        if remaining > _EPS:
            notes.append("يُحوَّل المتبقي إلى حساب العميل (ذمة عليه).")
        else:
            notes.append("الفاتورة مسدّدة بالكامل ✔")

        if self.method == "installment" and remaining > _EPS:
            try:
                count = int(parse_number(
                    self.installments_var.get(), "عدد الأقساط", positive=True
                ))
                notes.append(
                    f"{count} أقساط × {format_money(remaining / count)}"
                )
            except (NumberParseError, ValueError):
                pass

        self.note_label.configure(text="  •  ".join(notes), text_color="#6b7280")

    # ======================
    # الاعتماد
    # ======================
    def _line_method_single(self):
        if self.is_deferred:
            label = self.sub_method_var.get()
            for code, text in RECEIPT_PAYMENT_METHODS.items():
                if text == label:
                    return code
            return "cash"

        if self.is_store_credit:
            return STORE_CREDIT

        return self.method

    def _collect(self):
        """يبني الحالة النهائية أو يرفع ValueError برسالة للمستخدم."""

        lines = []
        installments = None

        if self.is_mixed:
            label_to_code = {
                **{text: code for code, text in RECEIPT_PAYMENT_METHODS.items()},
                INVOICE_PAYMENT_METHODS[STORE_CREDIT]: STORE_CREDIT,
            }

            for row in self.rows:
                text = row["amount_var"].get().strip()

                if not text:
                    continue

                amount = parse_number(text, "المبلغ")

                if amount <= _EPS:
                    continue

                lines.append({
                    "method": label_to_code.get(
                        row["method_var"].get(), "cash"
                    ),
                    "amount": round_money(amount),
                    "reference": row["reference_entry"].get().strip(),
                })

            if not lines:
                raise ValueError("أدخل مبلغاً لوسيلة دفع واحدة على الأقل")

            used_credit = round_money(sum(
                line["amount"] for line in lines
                if line["method"] == STORE_CREDIT
            ))

            if used_credit > self.credit_available + _EPS:
                raise ValueError(
                    "المبلغ المأخوذ من رصيد المتجر أكبر من المتاح "
                    f"({format_money(self.credit_available)})"
                )

        else:
            amount = round_money(
                parse_number(self.amount_var.get(), "المبلغ المدفوع")
            )

            reference = (
                self.reference_entry.get().strip()
                if self.reference_entry is not None else ""
            )

            if self.is_store_credit and amount > self.credit_available + _EPS:
                raise ValueError(
                    "المبلغ أكبر من رصيد المتجر المتاح "
                    f"({format_money(self.credit_available)})"
                )

            if self.method == "installment":
                installments = int(parse_number(
                    self.installments_var.get(), "عدد الأقساط", positive=True
                ))

            if amount > _EPS:
                lines.append({
                    "method": self._line_method_single(),
                    "amount": amount,
                    # المرجع يُحفظ على السند للوسائل الفعلية
                    # وفي تفاصيل الفاتورة للخيارات المؤجلة
                    "reference": "" if self.is_deferred else reference,
                })

        paid = round_money(sum(line["amount"] for line in lines))

        if paid > self.total + _EPS:
            raise ValueError(
                f"المبلغ المدفوع ({format_money(paid)}) أكبر من إجمالي "
                f"الفاتورة ({format_money(self.total)})"
            )

        return {
            "method": self.method,
            "lines": lines,
            "paid": paid,
            "installments": installments,
            "reference": (
                self.reference_entry.get().strip()
                if not self.is_mixed and self.reference_entry is not None
                else ""
            ),
            "details": self._details_text(lines, paid, installments),
        }

    def _details_text(self, lines, paid, installments):
        remaining = round_money(self.total - paid)
        label = INVOICE_PAYMENT_METHODS.get(self.method, self.method)
        reference = (
            self.reference_entry.get().strip()
            if not self.is_mixed and self.reference_entry is not None else ""
        )

        if self.is_mixed:
            names = {**RECEIPT_PAYMENT_METHODS,
                     STORE_CREDIT: INVOICE_PAYMENT_METHODS[STORE_CREDIT]}
            return " + ".join(
                f"{names.get(line['method'], line['method'])} "
                f"{_money_text(line['amount'])}"
                for line in lines
            )

        if self.method == "installment":
            text = f"تقسيط: {installments} أقساط"

            if remaining > _EPS:
                text += f" × {_money_text(remaining / installments)}"

            return f"{text} — {reference}" if reference else text

        if self.is_deferred:
            return f"{label}: {reference}" if reference else ""

        return ""

    def _confirm(self):
        if self._finished:
            return

        try:
            state = self._collect()
        except ValueError as error:
            messagebox.showerror("خطأ", str(error), parent=self)
            return

        self._finished = True
        callback = self.on_done
        self._release()

        if callback:
            callback(state)

    def _cancel(self):
        if self._finished:
            return

        self._finished = True
        callback = self.on_cancel
        self._release()

        if callback:
            callback()

    def _release(self):
        try:
            self.grab_release()
        except tk.TclError:
            pass

        self.destroy()

    # ======================
    # حجم النافذة وجعلها نمطية
    # ======================
    def _fit(self, center=False):
        self.update_idletasks()
        height = self.winfo_reqheight()

        if center:
            try:
                top = self._parent.winfo_toplevel()
                x = top.winfo_rootx() + (top.winfo_width() - self.width) // 2
                y = top.winfo_rooty() + (top.winfo_height() - height) // 2
            except tk.TclError:
                x, y = 200, 100

            self.geometry(f"{self.width}x{height}+{max(x, 0)}+{max(y, 0)}")
        else:
            self.geometry(f"{self.width}x{height}")

    def _make_modal(self):
        try:
            self.transient(self._parent.winfo_toplevel())
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass
