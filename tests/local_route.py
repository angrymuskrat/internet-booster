import ipaddress, json, sys
from pathlib import Path
ip = str(ipaddress.IPv4Address(sys.argv[1]))
path = Path("generated/xray.json")
config = json.loads(path.read_text())
config["outbounds"].append(dict(tag="local-test", protocol="freedom", settings={
    "finalRules": [dict(action="allow", ip=[ip], network="tcp", port="8090"),
                   dict(action="block", ip=["0.0.0.0/0", "::/0"])]}))
config["routing"]["rules"].insert(0, dict(type="field", ip=[ip], port="8090",
                                          network="tcp", outboundTag="local-test"))
path.write_text(json.dumps(config))
