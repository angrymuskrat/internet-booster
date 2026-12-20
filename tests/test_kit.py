from pathlib import Path
import unittest
from unittest.mock import patch, Mock

import yaml

from booster.__main__ import validate
from booster.dns_records import Records
from booster.ssh_host import gost


class KitTest(unittest.TestCase):
    def setUp(self):
        self.config = yaml.safe_load(Path("inventory.example.yml").read_text())

    def test_inventory(self):
        self.assertEqual(len(validate(self.config)), 3)
        for key in ("ip", "name"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate({**self.config, "relays": [{"name": "a", "ip": "192.0.2.11",
                                                     key: self.config["origin"][key]}]})

    @patch("booster.ssh_host.run")
    def test_relay(self, run):
        entry = dict(owner="a" * 32, origin_ip="192.0.2.10", ip="192.0.2.20")
        gost(None, entry)
        self.assertIn("192.0.2.20 192.0.2.10", run.call_args.args[2])
        for bad in ("192.0.2.10", "bad address", "192.0.2.1;exit"):
            with self.assertRaises(ValueError):
                gost(None, dict(entry, ip=bad))
        run.assert_called_once()

    def test_dns(self):
        api = Records("a" * 32, "dummy")
        name, ip = "relay.example.org", "192.0.2.20"
        row = dict(name=name, type="A", content=ip, proxied=False, id="1")
        api.request = Mock(return_value=[row])
        self.assertEqual(api.ensure(name, ip), "1")
        api.request.return_value = [dict(row, proxied=True)]
        with self.assertRaises(ValueError):
            api.ensure(name, ip)
        self.assertEqual([c.args[0] for c in api.request.call_args_list], ["GET", "GET"])
        api.request.side_effect = [[], row]
        self.assertEqual(api.ensure(name, ip), "1")
        self.assertEqual(api.request.call_args.args[0], "POST")
