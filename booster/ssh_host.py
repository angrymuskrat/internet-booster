import base64
import hashlib
from ipaddress import IPv4Address
import re
from contextlib import contextmanager
from pathlib import Path
from shlex import quote


@contextmanager
def connect(host, config, known_hosts, key_only=False, sock=None):
    import paramiko

    class ConfirmKey(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self, client, hostname, key):
            digest = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
            fingerprint = "SHA256:" + digest
            print(f"New SSH host {hostname} ({key.get_name()}): {fingerprint}")
            if input("Verify in the provider console and type the fingerprint: ").strip() != fingerprint:
                raise ValueError("Host key not confirmed")
            client.get_host_keys().add(hostname, key.get_name(), key)
            client.save_host_keys(str(known_hosts))

    key = config.get("SSH_KEY_PATH")
    password = None if key_only else config.get("PASSWORD")
    with paramiko.SSHClient() as client:
        client.load_system_host_keys()
        if known_hosts.exists():
            client.load_host_keys(str(known_hosts))
        client.set_missing_host_key_policy(ConfirmKey())
        client.connect(host, port=int(config.get("SSH_PORT", 22)), username=config["USERNAME"],
                       key_filename=key, password=password, allow_agent=not key_only,
                       look_for_keys=not key_only and not password and not key,
                       timeout=15, banner_timeout=20, auth_timeout=30, sock=sock)
        client.get_transport().set_keepalive(15)
        yield client


def run(client, command, data="", *, root=False, label, timeout=180, errors=None):
    if root and client.get_transport().get_username() != "root":
        command = "sudo -n sh -c " + quote(command)
    with client.get_transport().open_session(timeout=20) as channel:
        channel.settimeout(timeout)
        channel.set_combine_stderr(True)
        channel.exec_command(command)
        if data:
            channel.sendall(data.encode())
        channel.shutdown_write()
        output = bytearray()
        while chunk := channel.recv(32768):
            output.extend(chunk)
            if len(output) > 131072:
                del output[:-65536]
        code = channel.recv_exit_status()
        if code:
            detail = (errors or {}).get(code, f"remote exit {code}")
            raise RuntimeError(f"{label}: {detail}")
        return output.decode(errors="replace").strip()


def gost(client, entry, remove=False):
    if not re.fullmatch("[a-f0-9]{32}", entry["owner"]):
        raise ValueError("Invalid relay project ID in registry")
    project = "booster-relay-" + entry["owner"]
    directory = "/opt/" + project
    owner = quote(entry["owner"])
    ip = str(IPv4Address(entry["ip"]))
    common = f"set -eu\numask 077\nd={quote(directory)}\n"
    if remove:
        script = common + f"""
test -d "$d" || exit 0
cd "$d"
if test ! -e owner && test -z "$(ls -A)"; then rmdir "$d"; exit 0; fi
test "$(cat owner)" = {owner}
if test -f compose.yml; then docker compose -p {project} down; fi
rm -f compose.yml compose.tmp .env
test "$(ls -A)" = owner
rm owner
rmdir "$d"
"""
    else:
        origin = str(IPv4Address(entry["origin_ip"]))
        if ip == origin:
            raise ValueError("Relay cannot forward to itself")
        template = (Path(__file__).resolve().parents[1] / "deploy/relay/compose.yaml").read_bytes()
        encoded = base64.b64encode(template).decode()
        script = common + f"""
ip -o -4 addr show | awk '{{print $4}}' | cut -d/ -f1 | grep -Fxq -- {ip}
if ! docker compose version >/dev/null 2>&1; then
  . /etc/os-release
  test "$ID/$VERSION_ID" = ubuntu/24.04
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -y docker.io docker-compose-v2
  systemctl enable --now docker
fi
mkdir -p "$d"
cd "$d"
if test -z "$(ls -A)"; then printf '%s\\n' {owner} > owner; fi
test "$(cat owner)" = {owner}
printf '%s' '{encoded}' | base64 -d > compose.tmp
printf 'RELAY_IP=%s\\nORIGIN_IP=%s\\n' {ip} {origin} > .env
docker compose -p {project} -f compose.tmp config --quiet
mv compose.tmp compose.yml
docker compose -p {project} up -d --wait
"""
    run(client, "sh -s", script, root=True, label=f"GOST {'remove' if remove else 'deploy'} {entry['ip']}",
        timeout=600)
