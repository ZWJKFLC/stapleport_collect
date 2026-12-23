import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import ROUND_CEILING, Decimal
from http.client import HTTPSConnection
from urllib.parse import parse_qsl, urlencode

ORIGIN = r"https://[a-z0-9.-]+\.[a-z]{2,}"
IDENTIFIER = r"[0-9a-f]{32}"
TITLE = "ERPNext invoice"
CENT = Decimal("0.01")


class Rejected(ValueError):
    pass


def require(condition):
    if not condition:
        raise Rejected("Collect verification failed")


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def amount(value):
    number = Decimal(str(value))
    require(number.is_finite() and 0 < number < 10**12 and number == number.quantize(CENT))
    return format(number, ".2f")


@dataclass(frozen=True)
class Quote:
    money: str
    rate: str
    day: str

    @classmethod
    def eur(cls, total, rate, day):
        require(matches(r"[0-9]{1,2}\.[0-9]{1,8}", rate) and Decimal(rate) > 0)
        price = (Decimal(amount(total)) * Decimal(rate)).quantize(CENT, rounding=ROUND_CEILING)
        return cls(amount(price), rate, day)

    def current(self):
        require(matches(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", self.day))
        try:
            age = datetime.now(timezone.utc).date() - date.fromisoformat(self.day)
        except ValueError as error:
            raise Rejected("Invalid quote date") from error
        require(age.days >= 0)
        return age.days <= 4


@dataclass(frozen=True)
class Gateway:
    pid: str
    key: str = field(repr=False)
    origin: str
    notify: str
    back: str
    network: str = "sp-testnet"

    def __post_init__(self):
        require(self.network in ("sp-testnet", "bsc"))
        require(matches(r"[1-9][0-9]{0,11}", self.pid) and matches(r"[!-~]{32,128}", self.key))
        require(matches(ORIGIN, self.origin) and self.notify != self.back)
        for url in (self.notify, self.back):
            require(matches(ORIGIN + r"/[a-zA-Z0-9_./-]+", url))

    @property
    def asset(self):
        return "usdt" if self.network == "bsc" else "usdsp"

    def sign(self, fields):
        message = "&".join(
            f"{k}={fields[k]}" for k in sorted(fields)
            if k not in ("sign", "sign_type") and fields[k] != ""
        )
        return hashlib.md5((message + self.key).encode("utf-8")).hexdigest()

    def credential_tag(self, order):
        require(matches(IDENTIFIER, order))
        return hmac.digest(self.key.encode(), ("erpnext-collect:" + order).encode(), "sha256").hex()

    def connection(self, timeout):
        return HTTPSConnection(self.origin.removeprefix("https://"), timeout=timeout)

    def request(self, path, fields=None):
        connection = self.connection(20 if path == "/mapi.php" else 5)
        try:
            if fields is None:
                connection.request("GET", path)
            else:
                body = urlencode(dict(fields, sign_type="MD5", sign=self.sign(fields)))
                connection.request("POST", path, body, {"Content-Type": "application/x-www-form-urlencoded"})
            response = connection.getresponse()
            lookup = path == "/api.php" and fields is not None and "trade_no" not in fields
            require(response.status == 200 or (lookup and response.status == 400))
            raw = response.read(16385)
            require(len(raw) <= 16384)
            data = json.loads(raw, object_pairs_hook=unique)
            require(isinstance(data, dict))
            if fields is not None:
                require(type(data.get("code")) is int)
                require(data["code"] == (1 if response.status == 200 else -1))
            return data
        finally:
            connection.close()

    def quote(self, currency, total):
        original = amount(total)
        if currency == "USD":
            return Quote(original, "1", "")
        require(currency == "EUR")
        fx = self.request("/fx/eur")
        require(fx.get("currency") == "EUR")
        quote = Quote.eur(original, fx.get("usd"), fx.get("date"))
        require(quote.current())
        return quote

    def terms(self, order, money):
        require(matches(IDENTIFIER, order) and amount(money) == money)
        return dict(pid=self.pid, type=self.asset, out_trade_no=order, name=TITLE, money=money)

    def lookup(self, order, money, *, current):
        expected = self.terms(order, money)
        data = self.request("/api.php", dict(act="order", pid=self.pid, out_trade_no=order))
        require(type(data.get("code")) is int)
        if data["code"] == -1:
            missing = dict(code=-1, msg="Order not found")
            if current and data == missing:
                return None
            missing.update(collect_status="not_found", out_trade_no=order, pid=int(self.pid))
            creating = dict(missing, msg="Order creation unresolved", collect_status="creating")
            require(type(data.get("pid")) is int and (data == missing or (current and data == creating)))
            return None
        expected.update(code=1, pid=int(self.pid), network=self.network, currency=self.asset.upper())
        require(all(type(data.get(k)) is type(v) and data[k] == v for k, v in expected.items()))
        require(matches(IDENTIFIER, data.get("trade_no")))
        return data["trade_no"]

    def issue(self, order, money):
        fields = self.terms(order, money)
        fields.update(notify_url=self.notify, return_url=self.back, clientip="127.0.0.1")
        data = self.request("/mapi.php", fields)
        require(matches(IDENTIFIER, data.get("trade_no")))
        require(matches(re.escape(self.origin) + "/pay/" + IDENTIFIER, data.get("payurl")))
        return data["trade_no"], data["payurl"]

    def authenticate(self, raw, *, checkout=False):
        require((checkout or self.network == "bsc") and 0 < len(raw) <= 2048)
        pairs = parse_qsl(raw.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                          errors="strict", max_num_fields=9)
        fields = unique(pairs)
        keys = set("pid type out_trade_no trade_no money trade_status sign_type sign".split())
        require(set(fields) == (keys if checkout else keys | {"name"}))
        require(fields["sign_type"] == "MD5" and matches(IDENTIFIER, fields["sign"]))
        require(all(not re.search(r"[&\x00-\x1f\x7f]", value) for value in fields.values()))
        require(hmac.compare_digest(fields["sign"], self.sign(fields)))
        require(fields["pid"] == self.pid and fields["type"] == self.asset)
        require(fields["trade_status"] == ("CHECKOUT" if checkout else "TRADE_SUCCESS"))
        require(matches(IDENTIFIER, fields["trade_no"]))
        require(matches(IDENTIFIER, fields["out_trade_no"]))
        return fields

    def verify(self, fields, order, trade, money):
        require(self.network == "bsc" and matches(IDENTIFIER, trade))
        expected = dict(self.terms(order, money), trade_no=trade)
        require(all(fields[k] == v for k, v in expected.items()))
        result = self.request("/api.php", dict(act="order", pid=self.pid, trade_no=trade, out_trade_no=order))
        expected.update(pid=int(self.pid), network="bsc", currency="USDT", status=1, collect_status="paid")
        require(all(type(result.get(k)) is type(v) and result[k] == v for k, v in expected.items()))
