import frappe
from markupsafe import escape
from werkzeug.wrappers import Response

from stapleport_collect.gateway import IDENTIFIER, matches, require
from stapleport_collect.orders import ROUTE, RevisedQuote, checkout_url, payable, settle


def reply(text, status=200):
    return Response(text, status=status, mimetype="text/plain", headers={
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })


def review(revised):
    quote = revised.quote
    mode = "Test payment only. The invoice will remain unpaid." if revised.asset == "USDSP" else "BNB Smart Chain"
    response = reply(
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        '<title>Review the new exchange rate</title><h1>Review the new exchange rate</h1>'
        '<p>The previous quote expired. Check the new amount before continuing.</p>'
        f'<p>Invoice total: EUR {escape(revised.total)}</p>'
        f'<p>1 EUR = {escape(quote.rate)} USD on {escape(quote.day)}.</p>'
        f'<p>New amount: {escape(quote.money)} {escape(revised.asset)}. {mode}</p>'
        f'<a href="{escape(revised.url)}">Continue with the new amount</a></html>'
    )
    response.mimetype = "text/html"
    response.headers["Content-Security-Policy"] = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    return response


@frappe.whitelist(allow_guest=True, methods=["GET"])
def checkout(token=None, quoted=None, approval=None):
    try:
        require(frappe.request.path == ROUTE + "checkout")
        require(frappe.request.args.getlist("token") == [token])
        require(frappe.request.args.getlist("quoted") in ([], ["1"]))
        approvals = frappe.request.args.getlist("approval")
        require(not approvals and approval is None or
                approvals == [approval] and quoted == "1" and matches(IDENTIFIER, approval))
        result = checkout_url(token, quoted=quoted is not None, approval=approval)
        if isinstance(result, RevisedQuote):
            response = review(result)
        else:
            response = reply("", 303)
            response.headers["Location"] = result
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
