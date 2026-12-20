"""Runs inside the isolated probe. All subscription content stays in memory."""
import http.client
import hashlib
import json
import secrets
import socket
import ssl
import subprocess
import sys
import time
from urllib.parse import urlsplit


def fetch(url, node):
    host = node + ".example.test"
    conn = http.client.HTTPSConnection(node, 10443, timeout=30,
                                       context=ssl._create_unverified_context())
    conn.request("GET", urlsplit(url).path, headers={"Host": host, "User-Agent": "HiddifyNext/4.1.0"})
    response = conn.getresponse()
    assert response.status == 200, response.status
    return json.load(response)


def tunnel(outbound, node, target):
    endpoint = outbound["settings"]["vnext"][0]
    endpoint.update(address=node, port=10443)
    tls = outbound["streamSettings"]["tlsSettings"]
    tls.pop("allowInsecure", None)
    with socket.create_connection((node, 10443), timeout=5) as conn:
        with ssl._create_unverified_context().wrap_socket(conn, server_hostname=tls["serverName"]) as stream:
            tls["pinnedPeerCertSha256"] = hashlib.sha256(stream.getpeercert(True)).hexdigest()
    config = dict(inbounds=[dict(listen="127.0.0.1", port=10809, protocol="http")],
                  outbounds=[outbound])
    with subprocess.Popen(["xray", "run", "-c", "stdin:"], stdin=subprocess.PIPE,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            proc.stdin.write(json.dumps(config).encode())
            proc.stdin.close()
            for attempt in range(50):
                if proc.poll() is not None:
                    raise RuntimeError("Xray exited")
                try:
                    with socket.create_connection(("127.0.0.1", 10809), timeout=1):
                        break
                except OSError:
                    time.sleep(.1)
            nonce = secrets.token_hex(16)
            conn = http.client.HTTPConnection("127.0.0.1", 10809, timeout=15)
            conn.request("GET", f"http://{target}:8090/{nonce}")
            res = conn.getresponse()
            assert res.status == 200, res.status
            assert res.read().decode() == nonce
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def main(links, target):
    try:
        socket.create_connection((target, 8090), timeout=2).close()
    except OSError:
        pass
    else:
        raise RuntimeError("Client can reach target directly")
    names = ("relay1", "relay2")
    for node in names:
        profiles = fetch(links["xray"], node)
        sb = fetch(links["singbox"], node)
        for name in names:
            host = name + ".example.test"
            assert any(o.get("server") == host for o in sb["outbounds"])
            candidates = [p["outbounds"][0] for p in profiles]
            proxy = next(o for o in candidates if o["protocol"] == "vless"
                         and o["settings"]["vnext"][0]["address"] == host
                         and o["settings"]["vnext"][0]["port"] == 443
                         and o["streamSettings"]["network"] == "xhttp"
                         and o["streamSettings"]["security"] == "tls")
            if name == node:
                tunnel(proxy, node, target)
                print(node, "Xray VLESS XHTTP TLS passed", flush=True)


main(**json.load(sys.stdin))
