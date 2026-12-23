import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path

from stapleport_collect.gateway import Gateway, Rejected


class Loopback(Gateway):
    def connection(self, timeout):
        return HTTPConnection("127.0.0.1", self.port, timeout=timeout)


class LoopbackTests(unittest.TestCase):
    def test_recover_order_and_verify_notification(self):
        merchant = Loopback("403", secrets.token_hex(32), "https://pay.example.org",
                            "https://shop.example.org/notify", "https://shop.example.org/back", "bsc")
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = dict(PATH=os.environ["PATH"], EPAY_NETWORK=merchant.network, EPAY_PID=merchant.pid,
                   EPAY_KEY=merchant.key, EPAY_TREASURY="0x" + "2" * 40, EPAY_DB=str(folder / "test.sqlite"),
                   EPAY_ORIGIN=merchant.origin, EPAY_NOTIFY_URL=merchant.notify, EPAY_RETURN_URL=merchant.back)
        server = self.enterContext(subprocess.Popen(
            ["node", str(Path(__file__).with_suffix(".mjs").resolve())], cwd=Path(sys.argv[1]).resolve(),
            stdout=subprocess.PIPE, stdin=subprocess.PIPE, text=True, env=env,
        ))
        merchant.port = int(server.stdout.readline())
        order = secrets.token_hex(16)
        self.assertIsNone(merchant.lookup(order, "1.06", current=False))
        with self.assertRaises(Rejected):
            merchant.issue(order, "1.10")
        with self.assertRaises(Rejected):
            merchant.lookup(order, "1.10", current=False)
        self.assertIsNone(merchant.lookup(order, "1.10", current=True))
        trade, url = merchant.issue(order, "1.10")
        self.assertEqual(merchant.lookup(order, "1.10", current=False), trade)
        self.assertEqual(merchant.issue(order, "1.10"), (trade, url))
        with self.assertRaises(Rejected):
            merchant.lookup(order, "1.06", current=False)
        server.stdin.write("tick\n")
        server.stdin.flush()
        result = json.loads(server.stdout.readline())
        self.assertEqual(result["attempts"], [trade, trade])
        fields = merchant.authenticate(result["callback"].encode())
        merchant.verify(fields, order, trade, "1.10")
        self.assertEqual(merchant.lookup(order, "1.10", current=False), trade)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
