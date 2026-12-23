import hashlib
import json
import secrets
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode

from stapleport_collect.gateway import Gateway, Quote, Rejected, amount


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Gateway(
            "403", secrets.token_hex(32), "https://pay.example.org",
            "https://store.example.org/notify", "https://store.example.org/back", "bsc",
        )
        self.order = "a" * 32
        self.trade = "b" * 32
        self.url = "https://pay.example.org/pay/" + "c" * 32
        self.connection = Mock()
        factory = patch.object(Gateway, "connection", return_value=self.connection)
        factory.start()
        self.addCleanup(factory.stop)
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.fields = dict(
            pid="403", type="usdt", out_trade_no=self.order, name="ERPNext invoice",
            money="1.06", trade_no=self.trade, trade_status="TRADE_SUCCESS",
        )
        self.result = dict(self.fields, code=1, pid=403, status=1, network="bsc", currency="USDT",
                           collect_status="paid")
        self.result.pop("trade_status")

    def respond(self, data):
        self.response.read.return_value = json.dumps(data).encode()

    def sandbox(self):
        return Gateway("403", self.gateway.key, self.gateway.origin, self.gateway.notify, self.gateway.back)

    def signed(self, **changes):
        fields = dict(self.fields, **changes)
        return urlencode(dict(fields, sign_type="MD5", sign=self.gateway.sign(fields))).encode()

    def verify(self, raw):
        fields = self.gateway.authenticate(raw)
        self.gateway.verify(fields, self.order, self.trade, "1.06")

    def test_usd_exact_local_amount(self):
        self.assertEqual(self.gateway.quote("USD", 1), Quote("1.00", "1", ""))
        self.connection.request.assert_not_called()
        for invalid in ("0", "-0.01", "1000000000000", "12.345", "NaN", "Infinity"):
            with self.subTest(invalid=invalid), self.assertRaises(Rejected):
                amount(invalid)
        with self.assertRaises(Rejected):
            self.gateway.quote("CNY", "12")

    def test_eur_round_up_and_four_day_limit(self):
        today = datetime.now(timezone.utc).date()
        for days in (0, 4):
            day = str(today - timedelta(days=days))
            self.respond(dict(date=day, currency="EUR", usd="1.07000001"))
            self.assertEqual(self.gateway.quote("EUR", "0.99"), Quote("1.06", "1.07000001", day))
        self.connection.request.assert_called_with("GET", "/fx/eur")
        for days in (-1, 5):
            self.respond(dict(date=str(today - timedelta(days=days)), currency="EUR", usd="1.01"))
            with self.assertRaises(Rejected):
                self.gateway.quote("EUR", "0.99")

    def test_malformed_rate(self):
        for rate in ("0.00", "-1.2", "1e2", "1.111111111", 1, None):
            self.respond(dict(date=str(date.today()), currency="EUR", usd=rate))
            with self.assertRaises(Rejected):
                self.gateway.quote("EUR", "1")

    def test_saved_quotes_age_in_utc(self):
        today = datetime.now(timezone.utc).date()
        for days in (0, 4, 5, 8):
            date_string = str(today - timedelta(days=days))
            quote = Quote.eur("0.99", "1.07000001", date_string)
            self.assertEqual(quote.money, "1.06")
            self.assertEqual(quote.current(), days <= 4)
        for invalid in (None, "", "2026-02-31", str(today + timedelta(days=1))):
            with self.assertRaises(Rejected):
                Quote.eur("0.99", "1.07", invalid).current()

    def test_lookup_by_external_id_requires_explicit_absence_to_reprice(self):
        self.response.status = 400
        absent = dict(code=-1, msg="Order not found", collect_status="not_found",
                      pid=403, out_trade_no=self.order)
        self.respond(absent)
        self.assertIsNone(self.gateway.lookup(self.order, "1.06", current=False))
        method, path, body, _ = self.connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api.php"))
        fields = {key: values[0] for key, values in parse_qs(body).items()}
        self.assertEqual(fields["out_trade_no"], self.order)
        self.assertEqual(fields["sign"], self.gateway.sign(fields))
        self.assertNotIn("trade_no", fields)
        creating = dict(absent, msg="Order creation unresolved", collect_status="creating")
        self.respond(creating)
        self.assertIsNone(self.gateway.lookup(self.order, "1.06", current=True))
        for changed in (dict(code=-1, msg="Order not found"), dict(absent, pid=404),
                        dict(absent, out_trade_no="d" * 32), creating,
                        dict(absent, trade_no=self.trade), dict(absent, code=1), dict(absent, pid="403")):
            self.respond(changed)
            with self.assertRaises(Rejected):
                self.gateway.lookup(self.order, "1.06", current=False)
        self.respond(absent)
        for code in (200, 403, 404, 503):
            self.response.status = code
            with self.assertRaises(Rejected):
                self.gateway.lookup(self.order, "1.06", current=True)

    def test_lookup_existing_trade_verifies_original_terms(self):
        self.respond(self.result)
        self.assertEqual(self.gateway.lookup(self.order, "1.06", current=False), self.trade)
        for key, value in dict(pid="403", trade_no=None, out_trade_no="e" * 32, money="1.07",
                               type="usdsp", currency="USDSP", network="sp-testnet", name="changed").items():
            self.respond(dict(self.result, **{key: value}))
            with self.assertRaises(Rejected):
                self.gateway.lookup(self.order, "1.06", current=False)

    def test_wire_signature(self):
        payload = dict(a="0", empty="", z="two words", sign_type="MD5", sign="discard")
        expected = hashlib.md5(("a=0&z=two words" + self.gateway.key).encode()).hexdigest()
        self.assertEqual(self.gateway.sign(payload), expected)

    def test_sandbox_submission(self):
        sandbox = self.sandbox()
        self.respond(dict(code=1, trade_no=self.trade, payurl=self.url))
        self.assertEqual(sandbox.issue(self.order, "1.06"), (self.trade, self.url))
        method, path, body, headers = self.connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/mapi.php"))
        fields = {key: values[0] for key, values in parse_qs(body).items()}
        self.assertEqual(fields["type"], "usdsp")
        self.assertEqual(fields["sign"], sandbox.sign(fields))
        self.assertEqual(fields["money"], "1.06")
        self.assertNotIn(sandbox.key, body)

    def test_sandbox_cannot_settle(self):
        with self.assertRaises(Rejected):
            self.sandbox().authenticate(self.signed(type="usdsp"))
        self.connection.request.assert_not_called()

    def test_unsafe_gateway_and_redirects_rejected(self):
        for origin in ("http://pay.example.org", "https://user@pay.example.org", "https://pay.example.org/"):
            with self.assertRaises(Rejected):
                Gateway("403", self.gateway.key, origin, self.gateway.notify, self.gateway.back)
        for url in (self.url + "?next=x", self.url.replace("pay.", "other."), self.url.replace("/pay/", "/")):
            self.respond(dict(code=1, trade_no=self.trade, payurl=url))
            with self.assertRaises(Rejected):
                self.gateway.issue(self.order, "1.06")
        self.response.status = 302
        with self.assertRaises(Rejected):
            self.gateway.issue(self.order, "1.06")

    def test_duplicate_json_and_failed_order(self):
        for body in (b'{"code":1,"code":1}', b'{"code":true}', b'{"code":-1}', b"x" * 16385):
            self.response.read.return_value = body
            with self.assertRaises(Rejected):
                self.gateway.issue(self.order, "1.06")

    def test_verify_both_ids_signed_query(self):
        self.respond(self.result)
        self.verify(self.signed())
        method, path, body, headers = self.connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api.php"))
        fields = {key: values[0] for key, values in parse_qs(body).items()}
        self.assertEqual((fields["trade_no"], fields["out_trade_no"]), (self.trade, self.order))
        self.assertEqual(fields["sign"], self.gateway.sign(fields))

    def test_malformed_or_tampered_notification_never_queries(self):
        raw = self.signed()
        for invalid in (
            raw + b"&pid=403", raw.replace(b"1.06", b"1.07"), raw.replace(b"MD5", b"md5"),
            self.signed(trade_status="WAITING"), self.signed(name="X&Y"), self.signed(type="usdsp"),
            self.signed(pid="404"), self.signed(money="1.060"), self.signed(trade_no="c"*32),
            self.signed(out_trade_no="d"*32),
        ):
            with self.assertRaises(ValueError):
                self.verify(invalid)
        self.connection.request.assert_not_called()

    def test_live_query_mismatch(self):
        changes = dict(
            code=0, status=0, pid="403", trade_no="d"*32, out_trade_no="e"*32, name="changed",
            money="1.07", network="sp-testnet", currency="USDSP", type="usdsp", collect_status="test_paid",
        )
        for key, value in changes.items():
            self.respond(dict(self.result, **{key: value}))
            with self.subTest(key=key), self.assertRaises(Rejected):
                self.verify(self.signed())
        self.respond(dict(self.result, status=True))
        with self.assertRaises(Rejected):
            self.verify(self.signed())
