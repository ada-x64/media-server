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

JSON=$(cat <<EOF
{
  "listen_port":$PORT,
  "current_network_interface": "$VPN_INTERFACE",
  "random_port": false,
  "upnp": false
}
EOF
)

wget -O- --retry-connrefused --post-data "json=$JSON" http://127.0.0.1:8080/api/v2/app/setPreferences 2>&1

