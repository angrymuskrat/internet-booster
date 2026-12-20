"""Disposable Docker integration test. Run from the repository root."""
import argparse
import copy
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml


def load(role):
    return yaml.safe_load(Path(f"deploy/{role}/compose.yaml").read_text())["services"]


def topology():
    services = load("origin")
    for name, service in services.items():
        service.pop("ports", None)
        service["restart"] = "no"
        service["volumes"] = [name + ":" + service["volumes"][0].split(":")[1]]
        service["networks"] = ["storage"]
    panel = services["panel"]
    panel["build"] = "./deploy/origin/build"
    panel["image"] = "internet-booster-test:local"
    panel["networks"] += ["backend"]
    relay = load("relay")["relay"]
    relay.pop("ports")
    relay.update(networks=["backend", "client"], restart="no")
    for name in ("relay1", "relay2"):
        services[name] = copy.deepcopy(relay)
    services["probe"] = dict(image="python:3.11-slim", networks=["client"],
                             command=["sleep", "1800"])
    return dict(services=services, volumes={k: {} for k in ("panel", "db", "redis")},
                networks={"storage": {"internal": True}, "backend": {},
                          "client": {"internal": True}})


PROBE = """
import http.client
import socket
import ssl
import time

try:
    socket.getaddrinfo("panel", 443)
except socket.gaierror:
    pass
else:
    raise RuntimeError("Probe can resolve the origin directly")

def request(host, port, tls):
    with socket.create_connection((host, port), timeout=5) as conn:
        with (ssl._create_unverified_context().wrap_socket(
                conn, server_hostname="vpn.example.org") if tls else conn) as stream:
            cert = stream.getpeercert(binary_form=True) if tls else None
            stream.sendall(b"GET / HTTP/1.1\\r\\nHost: vpn.example.org\\r\\nConnection: close\\r\\n\\r\\n")
            response = http.client.HTTPResponse(stream)
            response.begin()
            if response.status >= 500:
                raise ValueError(f"HTTP {response.status}")
            return response.status, cert

deadline = time.monotonic() + 600
last = ""
while True:
    try:
        results = []
        for host in ("relay1", "relay2"):
            plain, _ = request(host, 10080, False)
            https, cert = request(host, 10443, True)
            results.append((plain, https, cert))
        if not results[0][2] or results[0] != results[1]:
            raise ValueError("Inconsistent responses")
        print("Both relays passed. HTTP %d, HTTPS %d, matching origin certificate" % results[0][:2])
        break
    except (OSError, http.client.HTTPException, ValueError) as error:
        if time.monotonic() >= deadline:
            raise
        state = f"{host}: {type(error).__name__} {error}"
        if state != last:
            print("Waiting for origin", state, flush=True)
            last = state
        time.sleep(5)
"""


PANEL_CHECK = """
import http.client
import json
import ssl
import time
from urllib.parse import urlsplit

for attempt in range(60):
    try:
        with open("/opt/hiddify-manager/data/current.json") as config:
            links = json.load(config)["panel_links"]
        paths = {urlsplit(link).path for link in links if link.startswith("https://")}
        if not paths:
            raise ValueError()
        for relay in ("relay1", "relay2"):
            for path in paths:
                conn = http.client.HTTPSConnection(relay, 10443, timeout=5,
                                                   context=ssl._create_unverified_context())
                conn.request("GET", path, headers={"Host": "vpn.example.org"})
                status = conn.getresponse().status
                conn.close()
                if 200 <= status < 400:
                    print(relay, "panel path", status, flush=True)
                    break
            else:
                raise ValueError()
        break
    except (OSError, KeyError, ValueError, http.client.HTTPException):
        time.sleep(3)
else:
    raise SystemExit("Panel paths unavailable")
"""

ECHO = """
import socketserver
import threading

class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        port = str(self.server.server_address[1]).encode()
        if isinstance(self.request, tuple):
            data, sock = self.request
            sock.sendto(port + data, self.client_address)
        else:
            self.request.sendall(port + self.request.recv(128))

for port in (80, 443, 8442, 8443, 8444, 8446):
    server = socketserver.UDPServer if port in (8444, 8446) else socketserver.TCPServer
    instance = server(("", port), Echo)
    threading.Thread(target=instance.serve_forever).start()
"""

CHECK_PORTS = """
import secrets
import socket
import time

for host in ("relay1", "relay2"):
    for port in (80, 443, 8442, 8443, 8444, 8446):
        udp = port in (8444, 8446)
        for attempt in range(10):
            try:
                with socket.socket(type=socket.SOCK_DGRAM if udp else socket.SOCK_STREAM) as conn:
                    conn.settimeout(3)
                    conn.connect((host, port + 10000))
                    payload = secrets.token_bytes(16)
                    conn.sendall(payload)
                    expected = str(port).encode() + payload
                    if conn.recv(128) != expected:
                        raise ConnectionError("Wrong response")
                    print(host, "UDP" if udp else "TCP", port, "OK")
                    break
            except OSError:
                if attempt == 9:
                    raise
                time.sleep(1)
"""


def vpn_check(project):
    from booster.deploy import READY, APPLY, PYTHON

    def execute(role, *args, data=b"", quiet=False):
        result = subprocess.run(["docker", "exec", "-i", f"{project}-{role}-1", *args],
                                input=data, capture_output=True, timeout=600)
        if result.returncode and not quiet:
            raise RuntimeError(f"{role}: {args[0]} failed ({result.returncode})")
        return result

    for _ in range(120):
        if not execute("panel", "sh", "-c", READY, quiet=True).returncode:
            break
        time.sleep(5)
    else:
        raise RuntimeError("Panel setup timed out")

    params = dict(origin="vpn.example.test", username="default",
                  relays=["relay1.example.test", "relay2.example.test"])

    def register():
        result = execute("panel", PYTHON, "-", json.dumps(params),
                         data=Path("booster/panel.py").read_bytes())
        return json.loads(next(line[8:] for line in result.stdout.splitlines()
                               if line.startswith(b"BOOSTER=")))

    links = register()
    if not links.pop("changed"):
        raise RuntimeError("Expected new domains on clean installation")
    execute("panel", "sh", "-c", APPLY)
    if register() != dict(links, changed=False):
        raise RuntimeError("Domains or subscriptions changed on second registration")
    print("Subscription links stable after apply", flush=True)
    target = subprocess.check_output(["docker", "inspect", "--format",
                                      "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                                      project + "-target-1"], text=True).strip()
    execute("panel", PYTHON, "-", target, data=Path("tests/local_route.py").read_bytes())
    execute("panel", "systemctl", "restart", "hiddify-xray")
    time.sleep(3)
    result = execute("probe", "python3", "-c", Path("tests/vpn_client.py").read_text(),
                     data=json.dumps(dict(links=links, target=target)).encode())
    print(result.stdout.decode(), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--relay-only", action="store_true")
    args = parser.parse_args()
    project = "booster-test-" + secrets.token_hex(4)
    env = dict(os.environ, ORIGIN_IP="panel", COMPOSE_DISABLE_ENV_FILE="1")
    for key in ("MYSQL_PASSWORD", "MYSQL_ROOT_PASSWORD", "REDIS_PASSWORD"):
        env[key] = secrets.token_hex(32)
    stack = topology()
    if args.relay_only:
        services = stack["services"]
        del services["db"], services["redis"], stack["volumes"], stack["networks"]["storage"]
        services["panel"] = dict(image=services["probe"]["image"], networks=["backend"],
                                 command=["python", "-c", ECHO])
    else:
        services = stack["services"]
        # Avoid requesting public certificates for disposable local names.
        services["panel"]["entrypoint"] = ["bash", "-ec",
            "sed -i '/^        wait_for_certificates$/c\\        :' scripts/install.sh; "
            "exec ./scripts/docker-init.sh"]
        services["probe"].update(image=services["panel"]["image"], pull_policy="never",
                                 entrypoint=["sleep"], command=["3600"],
                                 ulimits=services["panel"]["ulimits"])
        services["target"] = dict(image="python:3.11-slim", networks=["backend"],
                                  command=["python", "-c", Path("tests/target.py").read_text()])
    config = json.dumps(stack).encode()

    def compose(*args):
        subprocess.run(["docker", "compose", "-p", project,
                        "-f", "-", *args], input=config, env=env, check=True)

    try:
        compose("up", "--build", "-d")
        if args.relay_only:
            compose("exec", "-T", "probe", "python", "-c", CHECK_PORTS)
            return
        vpn_check(project)
        compose("exec", "-T", "probe", "python3", "-c", PROBE)
        compose("exec", "-T", "panel", "/opt/hiddify-manager/.venv313/bin/python", "-c", PANEL_CHECK)
        compose("exec", "-T", "redis", "sh", "-ec",
                'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli ping | grep -qx PONG')
        compose("exec", "-T", "db", "sh", "-ec",
                'MYSQL_PWD="$MYSQL_PASSWORD" mariadb -u "$MYSQL_USER" "$MYSQL_DATABASE" '
                '-Nse "SELECT COUNT(*) FROM user" | grep -Eq "^[0-9]+$"')
        print("Redis and panel database passed")
    finally:
        compose("down", "-v", "--timeout", "10")


if __name__ == "__main__":
    main()
