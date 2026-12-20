"""Check inventory offline or deploy to the configured hosts with --deploy."""
import argparse
from ipaddress import IPv4Address
from pathlib import Path
import re
import sys

import yaml


def valid_label(value):
    return isinstance(value, str) and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", value)


def validate(config):
    domain = config["domain"]
    if not isinstance(domain, str) or "." not in domain or not all(map(valid_label, domain.split("."))):
        raise ValueError("Invalid domain")
    if not isinstance(config["relays"], list) or not config["relays"]:
        raise ValueError("At least one relay is required")
    hosts = {}
    for node in [config["origin"], *config["relays"]]:
        name = node["name"]
        if not valid_label(name) or len(name + "." + domain) > 253:
            raise ValueError("Invalid host name")
        ip = IPv4Address(str(node["ip"]))
        if name in hosts or ip in hosts.values():
            raise ValueError("Names and addresses must be unique")
        hosts[name] = ip
    return hosts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("--deploy", action="store_true")
    parser.add_argument("--key", type=Path)
    parser.add_argument("--ssh-user", default="root")
    parser.add_argument("--user", default="default", help="Existing Hiddify user name")
    args = parser.parse_args()
    try:
        config = yaml.safe_load(args.inventory.read_text(encoding="utf-8"))
        hosts = validate(config)
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError):
        sys.exit("Invalid inventory. Check YAML, domain, unique names and IPv4 addresses.")
    print(f"Inventory OK: 1 origin, {len(hosts) - 1} relay(s)")
    if args.deploy:
        if not args.key or not args.key.expanduser().is_file():
            parser.error("--deploy requires --key pointing to an SSH private key")
        from .deploy import deploy
        deploy(config, hosts, args.key, args.ssh_user, args.user)
