#!/bin/sh
JSON=$(cat <<EOF
{
  "listen_port":0,
  "current_network_interface":"lo"
}
EOF
);

wget -O- --retry-connrefused --post-data "json=$JSON" http://127.0.0.1:8080/api/v2/app/setPreferences 2>&1'

