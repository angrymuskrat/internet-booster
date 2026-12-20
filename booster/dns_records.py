"""Cloudflare DNS-only A records. Never replace an existing record."""
from ipaddress import IPv4Address
import re


class Records:
    def __init__(self, zone_id, token):
        import requests

        if not re.fullmatch("[a-f0-9]{32}", zone_id) or not token:
            raise ValueError("Provide a Cloudflare zone ID and API token")
        self.url = f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records"
        self.api = requests.Session()
        self.api.headers["Authorization"] = "Bearer " + token

    def request(self, method, **kwargs):
        response = self.api.request(method, self.url, timeout=30, allow_redirects=False, **kwargs)
        if response.status_code not in (200, 201):
            raise RuntimeError(f"Cloudflare {method} failed (HTTP {response.status_code})")
        payload = response.json()
        if payload.get("success") is not True:
            raise RuntimeError(f"Cloudflare {method} failed")
        return payload["result"]

    def ensure(self, name, ip):
        ip = str(IPv4Address(ip))
        rows = self.request("GET", params={"name": name, "per_page": 100})
        if len(rows) >= 100:
            raise ValueError("Too many records at this name")
        addresses = [r for r in rows if r["type"] in ("A", "AAAA", "CNAME", "HTTPS", "SVCB", "NS")]
        if not addresses:
            return self.request("POST", json=dict(type="A", name=name, content=ip,
                                                 ttl=300, proxied=False))["id"]
        row = addresses[0]
        if (len(addresses) != 1 or row["type"] != "A" or row["name"] != name
                or row["content"] != ip or row.get("proxied") is not False):
            raise ValueError("Conflicting DNS records")
        return row["id"]
