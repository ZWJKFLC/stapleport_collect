import frappe
from frappe.model.document import Document

from stapleport_collect.gateway import require
from stapleport_collect.orders import V16, payment_link


class StapleportCollectSettings(Document):
    def on_payment_request_submission(self, request):
        if V16 and getattr(request, "_action", None) == "submit":
            frappe.flags.stapleport_submission = request
        return True

    def validate_transaction_currency(self, currency):
        require(currency in ("USD", "EUR"))

    def get_payment_url(self, **kwargs):
        require(kwargs.get("reference_doctype") == "Payment Request")
        return payment_link(kwargs["reference_docname"])
