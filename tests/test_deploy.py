from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from booster.deploy import configure_script, origin_script, verify_links
from booster.ssh_host import gost


class DeployTest(unittest.TestCase):
    def setUp(self):
        self.origin = "vpn.example.test"
        self.hosts = ["one.example.test", "two.example.test"]
        self.links = {k: f"https://{self.origin}/{k}/" for k in ("singbox", "xray")}

    @patch("booster.ssh_host.run")
    def test_shell_syntax(self, run):
        shell = Path("C:/Program Files/Git/bin/bash.exe")
        if not shell.exists():
            shell = shutil.which("bash")
        if not shell:
            self.skipTest("No Bash")
        gost(None, dict(ip="192.0.2.20", origin_ip="192.0.2.10", owner="a" * 32))
        for script in (run.call_args.args[2], origin_script("192.0.2.10"),
                       configure_script(self.origin, self.hosts, "test ' account")):
            subprocess.run([str(shell), "-n"], input=script.encode(), check=True)

    @patch("booster.deploy.requests.Session")
    def test_verify(self, client):
        fetch = client.return_value.__enter__.return_value.get
        xray = [{"outbounds": [{"settings": {"vnext": [{"address": h}]}} for h in self.hosts]}]
        sb = {"outbounds": [{"server": h} for h in self.hosts]}
        fetch.return_value.json.side_effect = [xray, sb]
        verify_links(self.links, self.origin, self.hosts)
        self.assertEqual(fetch.call_count, 2)
        with self.assertRaises(ValueError):
            verify_links(self.links, "other.example.test", self.hosts)
        self.assertEqual(fetch.call_count, 2)

    @patch("booster.deploy.time.sleep")
    @patch("booster.deploy.requests.Session")
    def test_missing_relay(self, client, sleep):
        client.return_value.__enter__.return_value.get.return_value.json.return_value = []
        with self.assertRaises(RuntimeError):
            verify_links(self.links, self.origin, self.hosts)
