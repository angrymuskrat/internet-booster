"""SSH deployment on fresh Ubuntu hosts."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit

import requests
from shlex import quote

from .ssh_host import connect, gost, run

ROOT = Path(__file__).resolve().parents[1]
PYTHON = "/opt/hiddify-manager/.venv313/bin/python"
APPLY = "bash /opt/hiddify-manager/scripts/apply_configs.sh --no-gui"
READY = "test -s data/current.json && ! pgrep -x install.sh >/dev/null && curl -ksSf -o /dev/null https://127.0.0.1/"


def origin_script(ip):
    source = ROOT / "deploy/origin"
    files = ("compose.yaml", "build/Dockerfile", "build/.dockerignore",
             "build/patch-lock.py", "build/test-v14-install-lock.py")
    script = f"""set -eu
umask 077
ip -o -4 addr show | awk '{{print $4}}' | cut -d/ -f1 | grep -Fxq -- {ip}
if ! docker compose version >/dev/null 2>&1; then
    . /etc/os-release
    test "$ID/$VERSION_ID" = ubuntu/24.04
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -y docker.io docker-compose-v2 </dev/null
    systemctl enable --now docker
fi
mkdir -p /opt/booster-origin
cd /opt/booster-origin
if test -z "$(ls -A)"; then echo {ip} > owner; fi
test "$(cat owner)" = {ip}
mkdir -p build
if ! test -f .env; then
    test ! -e db && test ! -e data || exit 31
    echo ORIGIN_IP={ip} > .env.tmp
    for key in MYSQL_PASSWORD MYSQL_ROOT_PASSWORD REDIS_PASSWORD; do
        value=$(od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]')
        test "${{#value}}" = 64
        echo "$key=$value" >> .env.tmp
    done
    mv .env.tmp .env
fi
"""
    for name in files:
        encoded = base64.b64encode((source / name).read_bytes()).decode()
        script += f"echo {encoded} | base64 -d > {name}.tmp\nmv {name}.tmp {name}\n"
    return script + "docker compose config --quiet\ndocker compose up --build -d\n"


def configure_script(origin, relays, username):
    params = json.dumps(dict(origin=origin, relays=relays, username=username))
    source = (ROOT / "booster/panel.py").read_text(encoding="utf8")
    return f"""set -eu
cd /opt/booster-origin
for attempt in $(seq 1 180); do
    if docker compose exec -T panel sh -c {quote(READY)} </dev/null; then break; fi
    sleep 5
done
docker compose exec -T panel sh -c {quote(READY)} </dev/null
docker compose exec -T panel {PYTHON} - {quote(params)} <<'PY'
{source}
PY
docker compose exec -T panel {APPLY} </dev/null > apply.log 2>&1
"""


def verify_links(links, origin, relays):
    # Only send the secret path to the configured HTTPS host.
    with requests.Session() as session:
        session.trust_env = False
        for kind in ("xray", "singbox"):
            url = links[kind]
            if urlsplit(url).netloc != origin or urlsplit(url).scheme != "https":
                raise ValueError("Unexpected subscription host")
            for attempt in range(6):
                try:
                    response = session.get(url, headers={"User-Agent": "HiddifyNext/4.1.0"},
                                           allow_redirects=False, timeout=20)
                    response.raise_for_status()
                    payload = response.json()
                    if kind == "singbox":
                        names = {o.get("server") for o in payload["outbounds"]}
                    else:
                        names = {v.get("address") for profile in payload for o in profile["outbounds"]
                                 for v in o.get("settings", {}).get("vnext", [])}
                    if set(relays) <= names:
                        break
                except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError):
                    pass
                if attempt == 5:
                    raise RuntimeError(f"Check DNS, certificate and relay entries in {kind} subscription")
                time.sleep(5)


def deploy(config, hosts, key, ssh_user, username):
    state = ROOT / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    ssh = dict(USERNAME=ssh_user, SSH_KEY_PATH=str(key.expanduser()))
    origin, *relays = hosts
    zone = config["domain"]
    def fqdn(name):
        return name + "." + zone

    with connect(str(hosts[origin]), ssh, state / "known_hosts", key_only=True) as master:
        print("Installing Hiddify")
        run(master, "sh -s", origin_script(hosts[origin]), root=True,
            label="Origin install", timeout=1800)
        for name in relays:
            print("Installing", name)
            owner = hashlib.sha256(fqdn(name).encode()).hexdigest()[:32]
            with connect(str(hosts[name]), ssh, state / "known_hosts", key_only=True) as relay:
                gost(relay, dict(ip=str(hosts[name]), origin_ip=str(hosts[origin]), owner=owner))
        print("Waiting for Hiddify, registering domains and applying settings")
        script = configure_script(fqdn(origin), list(map(fqdn, relays)), username)
        output = run(master, "sh -s", script, root=True, label="Configure panel", timeout=2100)
        result = json.loads(next(line[8:] for line in output.splitlines() if line.startswith("BOOSTER=")))
    path = state / (fqdn(origin) + "-" + secrets.token_hex(4) + ".json")
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        json.dump(result, stream, indent=2)
    print("Private subscription links saved to", path)
    verify_links(result, fqdn(origin), list(map(fqdn, relays)))
    print("HTTPS subscriptions verified")
