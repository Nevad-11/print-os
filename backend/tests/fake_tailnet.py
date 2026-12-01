"""Stand-in for the printos-tailnet helper in tests: same protocol, no network."""
import json
import sys
from pathlib import Path

args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
Path(args["-dir"], "tailscaled.state").write_text("{}")


def say(**st):
    print(json.dumps(st), flush=True)


say(state="Starting")
say(state="NeedsLogin", auth_url="https://login.tailscale.com/a/test")
say(state="Running", dns_name="printos.example.ts.net", ips=["100.64.0.7"], magic_dns=True, https=True,
    url="https://printos.example.ts.net/", target=args["-target"])
for line in sys.stdin:
    if line.strip() == "logout":
        say(state="LoggedOut")
        break
