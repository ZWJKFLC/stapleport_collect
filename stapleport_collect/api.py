import frappe
from werkzeug.wrappers import Response

from stapleport_collect.gateway import require
from stapleport_collect.orders import ROUTE, checkout_url, payable, settle


def reply(text, status=200):
    return Response(text, status=status, mimetype="text/plain", headers={
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })


@frappe.whitelist(allow_guest=True, methods=["GET"])
def checkout(token=None, quoted=None):
    try:
        require(frappe.request.path == ROUTE + "checkout")
        require(frappe.request.args.getlist("token") == [token])
        require(frappe.request.args.getlist("quoted") in ([], ["1"]))
        response = reply("", 303)
        response.headers["Location"] = checkout_url(token, quoted=quoted is not None)
        frappe.local.flags.commit = True
        return response
    except Exception:
        frappe.db.rollback()
        return reply("Checkout unavailable. If funds moved, contact the merchant before retrying.", 503)


@frappe.whitelist(allow_guest=True, methods=["GET"])
def notify(**kwargs):
    try:
        require(frappe.request.path == ROUTE + "notify")
        settle(frappe.request.query_string)
        frappe.local.flags.commit = True
    except Exception as error:
        frappe.db.rollback()
        return reply("fail", 400 if isinstance(error, ValueError) else 503)
    return reply("success")


@frappe.whitelist(allow_guest=True, methods=["GET"])
def receipt(**kwargs):
    return reply("Return to your invoice to check its balance. This page cannot confirm payment.")


@frappe.whitelist(allow_guest=True, methods=["POST"])
def preflight(**kwargs):
    try:
        request = frappe.request
        require(request.path == ROUTE + "preflight" and not request.query_string)
        require(request.method == "POST" and request.mimetype == "application/x-www-form-urlencoded")
        require(request.headers.get("X-Collect-Checkout") == "1")
        return reply("payable" if payable(request.get_data()) else "blocked")
    except Exception as error:
        return reply("fail", 400 if isinstance(error, ValueError) else 503)
