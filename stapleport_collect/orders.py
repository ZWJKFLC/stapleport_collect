import os
import secrets

import erpnext
import frappe

from stapleport_collect.gateway import IDENTIFIER, ORIGIN, Gateway, amount, matches, require

ORDER = "Stapleport Collect Order"
GATEWAY = "Stapleport Collect"
ROUTE = "/api/method/stapleport_collect.api."
V16 = erpnext.__version__.split(".")[0] == "16"
PENDING_STATUS = "Requested" if V16 else "Initiated"


def configured():
    config = frappe.conf.get("stapleport_collect") or {}
    site = frappe.conf.get("host_name")
    require(matches(ORIGIN, site))
    return Gateway(
        config.get("pid"),
        config["key"] if "key" in config else os.environ.get("STAPLEPORT_EPAY_KEY"),
        config.get("origin"),
        site + ROUTE + "notify",
        site + ROUTE + "receipt",
        config.get("network", "sp-testnet"),
    )


def terms(pr, gateway):
    require(pr.docstatus == 1 and pr.status in ("Requested", "Initiated"))
    require(not V16 or pr.status == PENDING_STATUS)
    require(pr.payment_request_type == "Inward" and pr.reference_doctype == "Sales Invoice")
    require(pr.payment_gateway == GATEWAY and pr.payment_channel in (None, "", "Email"))
    require(not pr.is_a_subscription and not pr.make_sales_invoice and pr.payment_account)
    require(pr.currency in ("USD", "EUR"))
    invoice = frappe.get_doc("Sales Invoice", pr.reference_name, for_update=True)
    account = frappe.get_doc("Payment Gateway Account", pr.payment_gateway_account, for_update=True)
    require(invoice.docstatus == 1 and not invoice.is_return and not invoice.is_pos)
    require(pr.company == invoice.company == account.company)
    require(pr.party_type == "Customer" and pr.party == invoice.customer)
    require(account.payment_gateway == GATEWAY and account.payment_account == pr.payment_account)
    require(pr.currency == invoice.currency == invoice.party_account_currency == account.currency)
    require(not pr.party_account_currency or pr.party_account_currency == pr.currency)
    total = amount(pr.grand_total)
    require(amount(pr.outstanding_amount) == total == amount(invoice.outstanding_amount))
    return dict(
        payment_request=pr.name, invoice=invoice.name, gateway_account=account.name,
        account=pr.payment_account, currency=pr.currency, total=total, network=gateway.network,
        origin=gateway.origin, merchant_id=gateway.pid, site_origin=frappe.conf.host_name,
    )


def match(order, expected):
    require(all(order.get(key) == value for key, value in expected.items()))


def payment_link(reference):
    require(frappe.session.user != "Guest" and isinstance(reference, str) and reference)
    gateway = configured()
    pr = frappe.get_doc("Payment Request", reference, for_update=True)
    pr.check_permission("read")
    if V16:
        submission = frappe.flags.pop("stapleport_submission", None)
        if submission is not None:
            require(submission.name == reference and submission.doctype == "Payment Request")
            require(submission._action == "submit" and pr.docstatus == 0)
            submission.check_permission("submit")
            pr = submission
    expected = terms(pr, gateway)
    token = frappe.db.get_value(ORDER, {"payment_request": pr.name}, "name", for_update=True)
    if token:
        match(frappe.get_doc(ORDER, token, for_update=True), expected)
    else:
        token = secrets.token_hex(16)
        frappe.get_doc(dict(doctype=ORDER, order_id=token, **expected)).insert(ignore_permissions=True)
    return frappe.conf.host_name + ROUTE + "checkout?token=" + token


def locked(token, gateway):
    require(matches(IDENTIFIER, token))
    order = frappe.get_doc(ORDER, token, for_update=True)
    match(order, dict(network=gateway.network, merchant_id=gateway.pid,
                      origin=gateway.origin, site_origin=frappe.conf.host_name))
    return order


def pending(order, gateway):
    require(not order.payment_entry)
    pr = frappe.get_doc("Payment Request", order.payment_request, for_update=True)
    require(pr.status == PENDING_STATUS)
    match(order, terms(pr, gateway))
    return pr


def checkout_url(token):
    gateway = configured()
    order = locked(token, gateway)
    pending(order, gateway)
    if not order.money:
        quote = gateway.quote(order.currency, order.total)
        order.db_set(dict(money=quote.money, rate=quote.rate, rate_date=quote.day))
        frappe.db.commit()
        order = locked(token, gateway)
        pending(order, gateway)
    if not order.trade_no:
        trade, url = gateway.issue(order.name, order.money)
        order.db_set(dict(trade_no=trade, checkout_url=url))
    frappe.db.commit()
    return order.checkout_url


def settle(raw):
    gateway = configured()
    fields = gateway.authenticate(raw)
    order = locked(fields["out_trade_no"], gateway)
    gateway.verify(fields, order.name, order.trade_no, order.money)
    if not order.payment_entry:
        pr = pending(order, gateway)
        entry = pr.set_as_paid()
        require(entry and entry.docstatus == 1 and entry.paid_to == order.account)
        require(entry.paid_to_account_currency == order.currency and amount(entry.received_amount) == order.total)
        require(frappe.db.get_value("Payment Request", pr.name, "status", for_update=True) == "Paid")
        order.db_set("payment_entry", entry.name)
    frappe.db.commit()
