import os
import secrets
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import frappe
from erpnext.accounts.doctype.payment_request.payment_request import PaymentRequest
from werkzeug.wrappers import Request

from stapleport_collect import api
from stapleport_collect.gateway import Gateway, Rejected
from stapleport_collect.orders import GATEWAY, ORDER, ROUTE, V16, configured
from stapleport_collect.stapleport_collect.doctype.stapleport_collect_settings.stapleport_collect_settings import (
    StapleportCollectSettings,
)


class FrameworkTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, STAPLEPORT_EPAY_KEY=secrets.token_hex(32)))
        self.site = "https://store.example.org"
        self.config = dict(network="bsc", origin="https://pay.example.org", pid="403")
        self.db = Mock()
        self.db.get_value.side_effect = self.value
        self.pr = PaymentRequest.__new__(PaymentRequest)
        self.pr.__dict__.update(
            doctype="Payment Request", docstatus=1, name="PR-1", payment_gateway=GATEWAY,
            status="Requested", payment_gateway_account="GA-1", payment_account="Cash", company="Test",
            reference_doctype="Sales Invoice", reference_name="SI-1", payment_channel=None,
            payment_request_type="Inward", is_a_subscription=0, make_sales_invoice=0, currency="EUR",
            party_type="Customer", party="Alice", grand_total=0.99, outstanding_amount=0.99,
            party_account_currency="EUR", subject="Invoice", email_to="buyer@example.org",
            precision=Mock(return_value=2), check_permission=Mock(), db_set=self.pr_field,
            create_payment_entry=Mock(side_effect=self.entry),
        )
        self.invoice = frappe._dict(
            name="SI-1", docstatus=1, company="Test", customer="Alice", currency="EUR", party_account_currency="EUR",
            outstanding_amount=0.99, is_pos=0, is_return=0,
        )
        self.documents = {
            "Payment Gateway": frappe._dict(gateway_controller=None),
            "Stapleport Collect Settings": StapleportCollectSettings.__new__(StapleportCollectSettings),
            "Payment Request": self.pr,
            "Sales Invoice": self.invoice,
            "Payment Gateway Account": frappe._dict(
                company="Test", name="GA-1", currency="EUR", payment_gateway=GATEWAY, payment_account="Cash",
            ),
        }
        self.original_gateway = None
        self.order = None
        frappe.local.session = frappe._dict(user="Administrator")
        frappe.local.form_dict = frappe._dict()
        frappe.local.lang = "en"
        frappe.local.flags = frappe._dict(in_test=True)
        self.enterContext(patch("frappe.translate.get_all_translations", return_value={}))
        self.enterContext(patch.multiple(
            frappe, db=self.db, get_doc=self.document, get_installed_apps=lambda: ["payments"],
            set_user=self.login, conf=frappe._dict(host_name=self.site, stapleport_collect=self.config),
        ))
        self.trade = "b" * 32
        self.url = self.config["origin"] + "/pay/" + "c" * 32
        self.status = 1
        self.fx = "1.07"
        self.issue_amount = "1.06"
        self.lookup_result = None
        self.transport = self.enterContext(patch.object(
            Gateway, "request", autospec=True, side_effect=lambda _, *args: self.send(*args),
        ))

    def value(self, doctype, *args, **kwargs):
        if doctype == "Sales Invoice":
            return frappe._dict(company="Test", customer_name="Alice")
        if doctype == ORDER:
            return self.order and self.order.name
        if doctype == "Payment Request":
            return self.pr.status
        raise AssertionError(doctype)

    def pr_field(self, key, value):
        setattr(self.pr, key, value)

    def document(self, doctype, *args, **kwargs):
        if isinstance(doctype, dict):
            self.assertEqual(doctype["doctype"], ORDER)
            self.order = frappe._dict(doctype, name=doctype["order_id"], insert=Mock())
            self.order.db_set = self.order_field
            self.documents[ORDER] = self.order
            return self.order
        return self.documents[doctype]

    def order_field(self, key, value=None):
        self.order.update(key if isinstance(key, dict) else {key: value})

    def login(self, user):
        frappe.local.session.user = user

    def entry(self):
        self.assertEqual(frappe.session.user, "Administrator")
        self.pr.status = "Paid"
        return frappe._dict(name="PE-1", docstatus=1, paid_to="Cash",
                            paid_to_account_currency="EUR", received_amount=0.99)

    def send(self, path, fields=None):
        if path == "/fx/eur":
            return dict(date=str(datetime.now(timezone.utc).date()), usd=self.fx, currency="EUR")
        if path == "/mapi.php":
            self.assertEqual(fields["money"], self.issue_amount)
            return dict(code=1, trade_no=self.trade, payurl=self.url)
        self.assertEqual(path, "/api.php")
        if "trade_no" not in fields:
            self.assertEqual(fields, dict(act="order", pid="403", out_trade_no=self.order.name))
            if isinstance(self.lookup_result, Exception):
                raise self.lookup_result
            if self.lookup_result is not None:
                return self.lookup_result
            return dict(code=-1, msg="Order not found", collect_status="not_found",
                        pid=403, out_trade_no=self.order.name)
        return dict(self.original_gateway.terms(self.order.name, self.issue_amount), pid=403, trade_no=self.trade,
                    status=self.status, network="bsc", currency="USDT", collect_status="paid")

    def get(self, method, query):
        self.login("Guest")
        frappe.local.flags.commit = False
        request = Request.from_values(path=ROUTE + method.__name__, query_string=query)
        with patch.object(frappe, "request", request):
            self.assertIn(method, frappe.guest_methods)
            result = frappe.call(method, **request.args)
            self.db.commit.assert_not_called()
            self.assertEqual(frappe.local.flags.commit, method != api.receipt and result.status_code < 400)
            return result

    def price(self):
        if V16:
            self.pr._action = "submit"
            self.pr.mute_email = 1
            self.pr.status = "Draft"
            self.documents["Payment Request"] = frappe._dict(
                name=self.pr.name, docstatus=0, check_permission=Mock()
            )
            self.pr.before_submit()
            self.assertNotIn("stapleport_submission", frappe.flags)
            self.documents["Payment Request"] = self.pr
            self.assertEqual(self.pr.status, "Requested")
        else:
            self.pr.set_payment_request_url()
            self.assertEqual(self.pr.status, "Initiated")
        query = "token=" + self.order.name
        self.assertEqual(self.pr.payment_url, self.site + ROUTE + "checkout?" + query)
        self.assertEqual(self.pr.payment_url, self.pr.get_payment_url())
        quoted = query + "&quoted=1"
        self.assertEqual(self.get(api.checkout, quoted).status_code, 503)
        self.transport.assert_not_called()
        response = self.get(api.checkout, query)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, self.site + ROUTE + "checkout?" + quoted)
        self.assertEqual(self.transport.call_count, 1)
        return query, quoted

    def start(self, fail_first=False):
        query, quoted = self.price()
        if fail_first:
            self.db.rollback.reset_mock()
            with patch.object(Gateway, "issue", side_effect=TimeoutError):
                self.assertEqual(self.get(api.checkout, quoted).status_code, 503)
            self.db.rollback.assert_called_once()
            self.assertEqual(self.order.money, "1.06")
        for request in [quoted, query]:
            response = self.get(api.checkout, request)
            self.assertEqual(response.status_code, 303)
            self.assertEqual(response.location, self.url)
        self.assertEqual(self.transport.call_count, 4 if fail_first else 3)
        gateway = configured()
        self.original_gateway = gateway
        fields = dict(gateway.terms(self.order.name, "1.06"), trade_no=self.trade, trade_status="TRADE_SUCCESS")
        return urlencode(dict(fields, sign_type="MD5", sign=gateway.sign(fields)))

    def signed_check(self, **changes):
        gateway = self.original_gateway
        fields = dict(gateway.terms(self.order.name, "1.06"), trade_no=self.trade, trade_status="CHECKOUT")
        del fields["name"]
        fields.update(changes)
        return urlencode(dict(fields, sign_type="MD5", sign=gateway.sign(fields)))

    def check(self, raw, marker="1", query="", content_type="application/x-www-form-urlencoded"):
        self.login("Guest")
        frappe.local.flags.commit = False
        request = Request.from_values(path=ROUTE + "preflight", query_string=query, method="POST",
                                      data=raw, content_type=content_type, headers={"X-Collect-Checkout": marker})
        request.get_data(as_text=True)
        with patch.object(frappe, "request", request):
            self.assertIn(api.preflight, frappe.guest_methods)
            result = frappe.call(api.preflight, **request.form)
            self.assertEqual(result.headers["Cache-Control"], "no-store")
            self.assertFalse(frappe.local.flags.commit)
            self.db.commit.assert_not_called()
            return result

    def test_checkout_checks_are_read_only_and_cannot_settle(self):
        notification = self.start()
        check = self.signed_check()
        self.assertEqual(self.check(check).data, b"payable")
        self.assertEqual(self.check(notification).status_code, 400)
        self.assertEqual(self.get(api.notify, check).data, b"fail")
        for invalid in [check + "&pid=403", check.replace("1.06", "1.07"), self.signed_check(type="usdsp"),
                        self.signed_check(pid="501"), self.signed_check(trade_status="TRADE_SUCCESS")]:
            self.assertEqual(self.check(invalid).status_code, 400)
        self.assertEqual(self.check(check, marker="0").status_code, 400)
        self.assertEqual(self.check(check, query="pid=403").status_code, 400)
        self.assertEqual(self.check(check, content_type="text/plain").status_code, 400)
        self.assertEqual(self.check(self.signed_check(trade_no="d" * 32)).data, b"blocked")
        self.assertEqual(self.check(self.signed_check(money="1.07")).data, b"blocked")
        self.assertEqual(self.transport.call_count, 3)
        self.pr.create_payment_entry.assert_not_called()
        self.assertEqual(self.get(api.notify, notification).data, b"success")
        self.assertEqual(self.check(check).data, b"blocked")
        self.pr.create_payment_entry.assert_called_once()

    def test_testnet_preflight_isolated(self):
        self.config["network"] = "sp-testnet"
        query = self.start()
        self.assertEqual(self.check(self.signed_check()).data, b"payable")
        self.assertEqual(self.check(self.signed_check(type="usdt")).status_code, 400)
        self.assertEqual(self.get(api.notify, query).data, b"fail")
        self.config["network"] = "bsc"
        live = configured()
        fields = dict(live.terms(self.order.name, "1.06"), trade_no=self.trade, trade_status="TRADE_SUCCESS")
        cross_network = urlencode(dict(fields, sign_type="MD5", sign=live.sign(fields)))
        self.assertEqual(self.get(api.notify, cross_network).data, b"fail")
        self.assertEqual(self.get(api.checkout, "token=" + self.order.name).status_code, 503)
        self.assertEqual(self.transport.call_count, 3)
        self.pr.create_payment_entry.assert_not_called()

    def test_stale_hosted_page_and_other_channels_are_blocked(self):
        query = self.start()
        check = self.signed_check()
        for doc, field, value in [
            (self.pr, "status", "Cancelled"), (self.pr, "grand_total", 1.01), (self.pr, "currency", "USD"),
            (self.pr, "payment_gateway", "Other"), (self.pr, "payment_channel", "Phone"),
            (self.invoice, "outstanding_amount", 0.50), (self.invoice, "docstatus", 2),
            (self.documents["Payment Gateway Account"], "payment_account", "Other"),
        ]:
            replacement = patch.dict(doc, {field: value}) if isinstance(doc, dict) else patch.object(doc, field, value)
            with self.subTest(field=field), replacement:
                self.assertEqual(self.check(check).data, b"blocked")
                self.assertEqual(self.get(api.checkout, "token=" + self.order.name).status_code, 503)
                self.assertEqual(self.get(api.notify, query).data, b"fail")
        self.pr.create_payment_entry.assert_not_called()
        self.assertEqual(self.check(check).data, b"payable")

    def test_historical_gateway_only_settles_original_trade(self):
        query = self.start()
        check = self.signed_check()
        gateway = self.original_gateway
        profile = dict(self.config, key=gateway.key)
        self.config.update(key=secrets.token_hex(32), pid="404", origin="https://next.example.org")
        self.assertEqual(self.get(api.notify, query).data, b"fail")
        frappe.conf.stapleport_collect_previous = [dict(profile, origin=self.config["origin"])]
        self.assertEqual(self.get(api.notify, query).data, b"fail")
        frappe.conf.stapleport_collect_previous = [profile]
        self.assertEqual(self.check(check).status_code, 400)
        self.assertEqual(self.get(api.checkout, "token=" + self.order.name).status_code, 503)
        self.assertEqual(self.transport.call_count, 3)
        self.status = 0
        self.assertEqual(self.get(api.notify, query).data, b"fail")
        self.pr.create_payment_entry.assert_not_called()
        self.status = 1
        for _ in range(2):
            self.assertEqual(self.get(api.notify, query).data, b"success")
            self.assertEqual(self.transport.call_args.args[0], gateway)
        self.pr.create_payment_entry.assert_called_once()

    def test_previous_key_cannot_authorize_a_new_trade(self):
        query = self.start()
        previous = dict(self.config, key=secrets.token_hex(32))
        frappe.conf.stapleport_collect_previous = [previous]
        old = configured(previous)
        fields = dict(old.terms(self.order.name, "1.06"), trade_no=self.trade, trade_status="TRADE_SUCCESS")
        invalid = urlencode(dict(fields, sign_type="MD5", sign=old.sign(fields)))
        self.assertEqual(self.get(api.notify, invalid).data, b"fail")
        self.assertEqual(self.transport.call_count, 3)
        self.assertEqual(self.get(api.notify, query).data, b"success")
        self.pr.create_payment_entry.assert_called_once()

    def test_legacy_order_settles_after_key_rotation(self):
        query = self.start()
        self.order.pop("credential_tag")
        self.config.update(key=secrets.token_hex(32))
        frappe.conf.stapleport_collect_previous = [dict(self.config, key=self.original_gateway.key)]
        self.assertEqual(self.get(api.notify, query).data, b"success")
        self.pr.create_payment_entry.assert_called_once()

    def test_inactive_gateway_only_reconciles_previous_orders(self):
        query = self.start()
        previous = dict(self.config, key=self.original_gateway.key)
        self.config.clear()
        frappe.conf.stapleport_collect_previous = [previous]
        self.assertEqual(self.get(api.checkout, "token=" + self.order.name).status_code, 503)
        self.assertEqual(self.check(self.signed_check()).data, b"fail")
        self.assertEqual(self.get(api.notify, query).data, b"success")
        self.pr.create_payment_entry.assert_called_once()

    def test_credential_tag_protects_issued_trade(self):
        query = self.start()
        gateway = self.original_gateway
        self.assertEqual(self.order.credential_tag, gateway.credential_tag(self.order.name))
        self.assertNotIn(gateway.key, str(self.order))
        self.config.update(key=secrets.token_hex(32))
        self.assertEqual(self.get(api.checkout, "token=" + self.order.name).status_code, 503)
        frappe.conf.stapleport_collect_previous = [dict(self.config, key=gateway.key)]
        self.assertEqual(self.get(api.notify, query).data, b"success")
        self.pr.create_payment_entry.assert_called_once()

    def test_issue_timeout_reuses_locked_quote(self):
        self.start(fail_first=True)

    def expire(self):
        self.order.rate_date = str(datetime.now(timezone.utc).date() - timedelta(days=8))
        self.transport.reset_mock()

    def test_expired_quote_requires_new_customer_approval(self):
        query, quoted = self.price()
        self.expire()
        self.fx = "1.11"
        self.issue_amount = "1.10"
        response = self.get(api.checkout, quoted)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.mimetype, "text/html")
        self.assertIn(b"1.10 USDT", response.data)
        self.assertIn(b"1 EUR = 1.11 USD", response.data)
        self.assertIn(b"EUR 0.99", response.data)
        self.assertIn(self.order.quote_revision.encode(), response.data)
        self.assertFalse(self.order.trade_no)
        self.assertEqual([call.args[1] for call in self.transport.call_args_list], ["/api.php", "/fx/eur"])
        confirm = quoted + "&approval=" + self.order.quote_revision
        for request in (query, quoted, quoted + "&approval=" + "f" * 32):
            self.assertEqual(self.get(api.checkout, request).status_code, 200)
        self.assertEqual(self.get(api.checkout, confirm + "&approval=" + "f" * 32).status_code, 503)
        self.assertFalse(self.order.trade_no)
        self.assertEqual(self.get(api.checkout, confirm).location, self.url)
        self.assertEqual(self.order.money, "1.10")
        self.assertEqual(self.order.trade_no, self.trade)
        self.expire()
        self.assertEqual(self.get(api.checkout, query).location, self.url)
        self.transport.assert_not_called()
        gateway = configured()
        self.original_gateway = gateway
        for money, expected in [("1.06", b"fail"), ("1.10", b"success"), ("1.10", b"success")]:
            fields = dict(gateway.terms(self.order.name, money), trade_no=self.trade, trade_status="TRADE_SUCCESS")
            event = urlencode(dict(fields, sign_type="MD5", sign=gateway.sign(fields)))
            self.assertEqual(self.get(api.notify, event).data, expected)
        self.assertEqual(self.order.total, "0.99")
        self.assertEqual(self.order.payment_entry, "PE-1")
        self.pr.create_payment_entry.assert_called_once()

    def test_old_approval_cannot_authorize_another_quote(self):
        self.config["network"] = "sp-testnet"
        query, quoted = self.price()
        self.expire()
        response = self.get(api.checkout, query)
        self.assertIn(b"Test payment only", response.data)
        self.assertIn(b"1.06 USDSP", response.data)
        revision = self.order.quote_revision
        self.expire()
        self.fx = "1.12"
        response = self.get(api.checkout, quoted + "&approval=" + revision)
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(self.order.quote_revision, revision)
        self.assertFalse(self.order.trade_no)
        self.assertIn(b"1.11 USDSP", response.data)
        self.pr.payment_gateway = "Other"
        self.assertEqual(self.get(api.checkout, quoted + "&approval=" + self.order.quote_revision).status_code, 503)
        self.assertFalse(self.order.trade_no)
        self.pr.create_payment_entry.assert_not_called()

    def test_unknown_trade_after_timeout_is_never_repriced(self):
        query, quoted = self.price()
        self.expire()
        previous = self.order.rate_date
        for result in [TimeoutError(), dict(code=-1, msg="Order not found"),
                       dict(code=-1, msg="Order not found", pid=403, out_trade_no=self.order.name,
                            collect_status="creating")]:
            self.lookup_result = result
            self.assertEqual(self.get(api.checkout, quoted).status_code, 503)
            self.assertFalse(self.order.trade_no)
            self.assertEqual(self.order.rate_date, previous)
        self.assertEqual([call.args[1] for call in self.transport.call_args_list], ["/api.php"] * 3)
        self.lookup_result = dict(configured().terms(self.order.name, "1.06"), code=1, pid=403,
                                  trade_no=self.trade, network="bsc", currency="USDT",
                                  status=0, collect_status="pending")
        self.assertEqual(self.get(api.checkout, query).location, self.url)
        self.assertEqual(self.order.trade_no, self.trade)
        self.assertEqual(self.order.rate_date, previous)
        self.assertEqual(self.order.money, "1.06")
        self.pr.create_payment_entry.assert_not_called()

    def test_recovered_trade_must_match_checkout(self):
        query, _ = self.price()
        self.expire()
        self.lookup_result = dict(configured().terms(self.order.name, "1.06"), code=1, pid=403,
                                  trade_no="f" * 32, network="bsc", currency="USDT",
                                  status=0, collect_status="pending")
        self.assertEqual(self.get(api.checkout, query).status_code, 503)
        self.assertFalse(self.order.trade_no)
        self.assertFalse(self.order.checkout_url)

    def test_legacy_gateway_keeps_an_unexpired_quote(self):
        self.lookup_result = dict(code=-1, msg="Order not found")
        self.start()

    def test_saved_quote_corruption_never_issues(self):
        query, _ = self.price()
        self.transport.reset_mock()
        self.order.money = "1.07"
        self.assertEqual(self.get(api.checkout, query).status_code, 503)
        self.transport.assert_not_called()

    def test_verified_payment_and_replay(self):
        query = self.start()
        self.assertEqual(self.get(api.receipt, query).status_code, 200)
        self.assertEqual(self.get(api.notify, query + "&pid=403").data, b"fail")
        self.status = 0
        self.assertEqual(self.get(api.notify, query).data, b"fail")
        self.pr.create_payment_entry.assert_not_called()
        self.status = 1
        for _ in range(2):
            self.assertEqual(self.get(api.notify, query).data, b"success")
        self.assertEqual(self.order.payment_entry, "PE-1")
        self.pr.create_payment_entry.assert_called_once()
        self.assertEqual(frappe.session.user, "Guest")

    def test_changed_invoice_refused(self):
        query = self.start()
        self.invoice.outstanding_amount = 0.98
        self.assertEqual(self.get(api.notify, query).data, b"fail")
        self.pr.create_payment_entry.assert_not_called()

    def test_sandbox_refused(self):
        self.config["network"] = "sp-testnet"
        query = self.start()
        self.assertEqual(self.get(api.notify, query).data, b"fail")
        self.assertEqual(self.transport.call_count, 3)
        self.pr.create_payment_entry.assert_not_called()

    def test_non_pending_requests_refused(self):
        query = self.start()
        wrong_status = "Initiated" if V16 else "Requested"
        for status in ["Draft", "Cancelled", "Paid", "Partially Paid", "Failed", wrong_status]:
            with self.subTest(status=status):
                self.pr.status = status
                self.assertEqual(self.get(api.checkout, "token=" + self.order.name).status_code, 503)
                self.assertEqual(self.get(api.notify, query).data, b"fail")
                self.pr.create_payment_entry.assert_not_called()

    def test_draft_link_refused(self):
        self.pr.docstatus = 0
        self.pr.status = "Requested"
        with self.assertRaises(Rejected):
            self.pr.get_payment_url()
        self.assertIsNone(self.order)

    @unittest.skipUnless(V16, "ERPNext 16 creates links before saving the submission")
    def test_submission_cannot_link_another_request(self):
        self.pr._action = "submit"
        self.documents["Stapleport Collect Settings"].on_payment_request_submission(self.pr)
        self.documents["Payment Request"] = frappe._dict(
            name="PR-2", docstatus=0, check_permission=Mock()
        )
        with self.assertRaises(Rejected):
            self.documents["Stapleport Collect Settings"].get_payment_url(
                reference_doctype="Payment Request", reference_docname="PR-2"
            )
        self.assertNotIn("stapleport_submission", frappe.flags)
        self.assertIsNone(self.order)

    def test_site_key_precedence(self):
        site_key = secrets.token_hex(32)
        self.config["key"] = site_key
        self.assertEqual(configured().key, site_key)
        self.config["key"] = ""
        with self.assertRaises(Rejected):
            configured()

    def test_cancelled_document_refused(self):
        query = self.start()
        self.pr.docstatus = 2
        self.assertEqual(self.get(api.notify, query).data, b"fail")
        self.pr.create_payment_entry.assert_not_called()


if __name__ == "__main__":
    unittest.main()
