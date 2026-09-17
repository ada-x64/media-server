#!/usr/bin/env python3
"""Idempotently connect Radarr, Sonarr, and Lidarr to qBittorrent and Prowlarr."""

from __future__ import annotations

import json
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

APPS = {
    "Radarr": {"port": 7878, "api": "v3", "category": "Movies", "category_field": "movieCategory", "root": "/data/movies"},
    "Sonarr": {"port": 8989, "api": "v3", "category": "TV Shows", "category_field": "tvCategory", "root": "/data/tv"},
    "Lidarr": {"port": 8686, "api": "v1", "category": "Music", "category_field": "musicCategory", "root": "/data/music"},
}
PROWLARR_PORT = 9696


def api_key(app: str) -> str:
    return ET.parse(f"/opt/media-server/{app.lower()}/config/config.xml").findtext("ApiKey") or ""


def sabnzbd_api_key() -> str:
    for line in Path("/opt/media-server/sabnzbd/config/sabnzbd.ini").read_text().splitlines():
        if line.startswith("api_key ="):
            return line.partition("=")[2].strip()
    raise RuntimeError("SABnzbd API key not found")


def call(port: int, key: str, method: str, endpoint: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{endpoint}", data=data, method=method,
        headers={"X-Api-Key": key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        payload = response.read()
    return json.loads(payload) if payload else None


def set_field(schema: dict, name: str, value) -> None:
    next(field for field in schema["fields"] if field["name"] == name)["value"] = value


def ensure_manager(name: str, settings: dict) -> None:
    port = settings["port"]
    key = api_key(name)
    api = settings["api"]
    roots = call(port, key, "GET", f"/api/{api}/rootfolder")
    if not any(root["path"] == settings["root"] for root in roots):
        root = {"path": settings["root"]}
        if name == "Lidarr":
            root.update({
                "name": "Music",
                "defaultMetadataProfileId": 1,
                "defaultQualityProfileId": 3,
                "defaultMonitorOption": "none",
                "defaultNewItemMonitorOption": "none",
            })
        call(port, key, "POST", f"/api/{api}/rootfolder", root)
        print(f"Added {name} root folder {settings['root']}")

    clients = call(port, key, "GET", f"/api/{api}/downloadclient")
    if not any(client["implementation"] == "QBittorrent" for client in clients):
        schemas = call(port, key, "GET", f"/api/{api}/downloadclient/schema")
        client = next(item for item in schemas if item["implementation"] == "QBittorrent")
        client.update({"enable": True, "name": "qBittorrent", "removeCompletedDownloads": True})
        set_field(client, "host", "gluetun")
        set_field(client, "port", 8080)
        set_field(client, "useSsl", False)
        set_field(client, "username", "")
        set_field(client, "password", "")
        set_field(client, settings["category_field"], settings["category"])
        call(port, key, "POST", f"/api/{api}/downloadclient", client)
        print(f"Connected {name} to qBittorrent with category {settings['category']}")

    if not any(client["implementation"] == "Sabnzbd" for client in clients):
        schemas = call(port, key, "GET", f"/api/{api}/downloadclient/schema")
        client = next(item for item in schemas if item["implementation"] == "Sabnzbd")
        client.update({"enable": True, "name": "SABnzbd", "removeCompletedDownloads": True})
        set_field(client, "host", "sabnzbd")
        set_field(client, "port", 8080)
        set_field(client, "useSsl", False)
        set_field(client, "apiKey", sabnzbd_api_key())
        set_field(client, settings["category_field"], settings["category"].lower())
        call(port, key, "POST", f"/api/{api}/downloadclient", client)
        print(f"Connected {name} to SABnzbd with category {settings['category'].lower()}")

    mappings = call(port, key, "GET", f"/api/{api}/remotepathmapping")
    if not any(mapping["host"].casefold() == "gluetun" and mapping["remotePath"] == "/downloads/" for mapping in mappings):
        call(port, key, "POST", f"/api/{api}/remotepathmapping", {
            "host": "gluetun", "remotePath": "/downloads/", "localPath": "/data/downloads/"
        })
        print(f"Added {name} remote path mapping")


def ensure_prowlarr_application(name: str, settings: dict) -> None:
    key = api_key("Prowlarr")
    applications = call(PROWLARR_PORT, key, "GET", "/api/v1/applications")
    if any(app["implementation"] == name for app in applications):
        return
    schemas = call(PROWLARR_PORT, key, "GET", "/api/v1/applications/schema")
    app = next(item for item in schemas if item["implementation"] == name)
    app["name"] = name
    app["enable"] = True
    app["syncLevel"] = "fullSync"
    set_field(app, "prowlarrUrl", "http://prowlarr:9696")
    set_field(app, "baseUrl", f"http://{name.lower()}:{settings['port']}")
    set_field(app, "apiKey", api_key(name))
    call(PROWLARR_PORT, key, "POST", "/api/v1/applications", app)
    print(f"Connected Prowlarr to {name}")


def main() -> None:
    for name, settings in APPS.items():
        ensure_manager(name, settings)
    for name, settings in APPS.items():
        ensure_prowlarr_application(name, settings)


if __name__ == "__main__":
    main()
