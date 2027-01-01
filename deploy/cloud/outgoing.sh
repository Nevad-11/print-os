#!/bin/sh
# The containers of PRINT OS Cloud may reach the Internet, and nothing of the host's private networks: neither its metadata address nor its
# neighbours. The service refuses these addresses itself (webhooks, AI servers); this is the second lock. Run at each start of Docker.
set -eu
net=172.30.87.0/24                                   # production.yaml
iptables -N PRINTOS-OUT 2>/dev/null || iptables -F PRINTOS-OUT
iptables -A PRINTOS-OUT -d "$net" -j RETURN          # between themselves
iptables -A PRINTOS-OUT -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
for to in 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16; do
  iptables -A PRINTOS-OUT -d "$to" -j REJECT
done
iptables -C DOCKER-USER -s "$net" -j PRINTOS-OUT 2>/dev/null || iptables -I DOCKER-USER -s "$net" -j PRINTOS-OUT
