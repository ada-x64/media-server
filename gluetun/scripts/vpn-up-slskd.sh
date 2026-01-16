#!/bin/sh

# NOTE: forwarded_port will be deprecated soon
PORT=${PORT:-$(cat /tmp/gluetun/forwarded_port)}
echo PORT="$PORT" 
echo VPN_INTERFACE="$VPN_INTERFACE"
echo PORTS="$PORTS"

if [ -z "$PORT" ]; then
	echo FAILED TO GET PORT!
	exit 1
fi
if [ -z "$VPN_INTERFACE" ]; then
	echo FAILED TO GET VPN_INTERFACE!
	exit 1
fi

sed /slskd/slskd.yml -i -Ee "s/^(\s+listen_port:\s+).*$/\1$PORT/"
