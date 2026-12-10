# Getting started

This walks through bringing up a capture machine and taking a first image with the CLI. For the scheduled service, see [operations](operations.md). For the
RP2350 board, see [firmware](firmware.md). For the config file in full, see
[configuration](configuration.md).

## What you need

A capture machine is a Linux host on the private `192.168.1.0/24` network with:

- A Basler ace 2 GigE camera, powered over PoE. (We use a UniFi PoE switch to power-cycle it, reducing heat generation)
- An RP2350-MINI(ETH) microcontroller (RP2350A + W5500) running the
  [firmware](firmware.md), one per rig. It is powered from 5 V (USB-C or the
  5 V pads), not over PoE, so it needs its own supply even though it stays
  cabled to the switch for data.
- A UniFi controller (local or reachable) and a PoE switch.
- The capture host's network interface cabled to said switch.

Software on the host:
- Python 3 with `venv`.
- The [Basler Pylon SDK](https://www.baslerweb.com/en/products/software/).
  `pypylon` is a binding to the SDK; `pip install` alone does not provide the
  runtime.
- `ffmpeg` for the timelapse and composite tools.
- `python3-tk` for the capture and timelapse GUIs.
- `jq` and `column` for probing the UniFi controller (below).
- Docker if you want to run the UniFi controller on the same host.

**Note:** `pypylon` requires the [Basler Pylon SDK](https://www.baslerweb.com/en/products/software/) installed on the host; the pip install alone is not enough.

The scheduled service assumes the repo is checked out at
`/home/aau/lotus-pto-camera` and writes to `/home/aau/lotus-data/`. If your
paths differ, edit `systemd/lotus-capture.service`, `systemd/lotus-capture.sh`,
and the CLI defaults in `main.py`.

## Python environment

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

`requirements.txt` pins the Python packages. System packages (Pylon SDK,
`ffmpeg`, `tkinter`, `jq`) are installed separately.

## Host network provisioning

The commands below set up the capture host side. They are templates with
hardcoded interface names (`enp6s0`), addresses, and paths. Check each value
against your machine before running it.

### Ethernet interface

This creates an nmcli connection named `local-lotusnet` on `enp6s0` with the
static address `192.168.1.1/24` and brings it up. The host is the `.1`
address on the private network.

```bash
sudo nmcli con add type ethernet ifname enp6s0 con-name local-lotusnet \
ipv4.method manual ipv4.addresses 192.168.1.1/24 \
ipv6.method disabled \
connection.autoconnect yes

sudo nmcli con up local-lotusnet
```

### NAT masquerade

This adds a NAT masquerade rule for `enp6s0` and saves it with
`iptables-persistent`, so the rule survives a reboot.

```bash
sudo iptables -t nat -A POSTROUTING -o enp6s0 -j MASQUERADE

sudo apt install iptables-persistent
sudo netfilter-persistent save
```

### UniFi controller in Docker

This runs the `jacobalberty/unifi` controller in Docker with host networking
and its config volume at `/home/aau/unifi/`.

```bash
#!/bin/bash
sudo docker run -d \
  --name=unifi-controller \
  -e PUID=1000 \
  -e PGID=1000 \
  -v /home/aau/unifi/:/config/ \
  --network=host \
  --restart unless-stopped \
  jacobalberty/unifi:latest
```

### Probe the UniFi controller

This logs into the controller, lists connected clients and infrastructure
devices, and tests the device endpoints. Use it to confirm the controller
address, credentials, and that the switch is visible. The login address and
credentials are set at the top of the block (`UNIFI_HOST`, `USERNAME`,
`PASSWORD`); set `DEVICE_ID` near the end to your switch before running it,
as the last block sends a `PUT` that sets `poe_mode` to `off` on port 3.

```bash
#!/usr/bin/env bash

set -euo pipefail

# Configuration
UNIFI_HOST="https://192.168.1.5:8443"
USERNAME="aau"
PASSWORD="aau"

COOKIE_JAR=$(mktemp)

cleanup() {
    rm -f "$COOKIE_JAR"
}
trap cleanup EXIT

echo "Logging into UniFi..."

LOGIN_RESPONSE=$(curl -sk \
    -c "$COOKIE_JAR" \
    -H "Content-Type: application/json" \
    -X POST \
    "${UNIFI_HOST}/api/auth/login" \
    -d "{
        \"username\":\"${USERNAME}\",
        \"password\":\"${PASSWORD}\"
    }")

if ! echo "$LOGIN_RESPONSE" | jq -e '.meta.rc == "ok"' >/dev/null 2>&1; then
    echo "Login via /api/auth/login failed, trying /api/login..."

    LOGIN_RESPONSE=$(curl -sk \
        -c "$COOKIE_JAR" \
        -H "Content-Type: application/json" \
        -X POST \
        "${UNIFI_HOST}/api/login" \
        -d "{
            \"username\":\"${USERNAME}\",
            \"password\":\"${PASSWORD}\"
        }")

    if ! echo "$LOGIN_RESPONSE" | jq -e '.meta.rc == "ok"' >/dev/null 2>&1; then
        echo "ERROR: Login failed"
        exit 1
    fi
fi

echo "Finding site..."

SITE=$(curl -sk \
    -b "$COOKIE_JAR" \
    "${UNIFI_HOST}/api/self/sites" |
    jq -r '.data[0].name')

if [[ -z "$SITE" || "$SITE" == "null" ]]; then
    echo "ERROR: Could not determine site name"
    exit 1
fi

echo "Using site: $SITE"
echo

CLIENTS=$(curl -sk \
    -b "$COOKIE_JAR" \
    "${UNIFI_HOST}/proxy/network/api/s/${SITE}/stat/sta")

if ! echo "$CLIENTS" | jq -e '.data' >/dev/null 2>&1; then
    echo "Falling back to legacy endpoint..."

    CLIENTS=$(curl -sk \
        -b "$COOKIE_JAR" \
        "${UNIFI_HOST}/api/s/${SITE}/stat/sta")
fi

echo "Connected Clients"
echo "================="

echo "$CLIENTS" | jq -r '
.data[] |
[
    (.hostname // .name // "unknown"),
    (.ip // "unknown"),
    .mac,
    (if .is_wired then "wired" else "wireless" end)
] | @tsv' |
column -t -s $'\t'


DEVICES=$(curl -sk \
    -b "$COOKIE_JAR" \
    "${UNIFI_HOST}/proxy/network/api/s/${SITE}/stat/device")

if ! echo "$DEVICES" | jq -e '.data' >/dev/null 2>&1; then
    DEVICES=$(curl -sk \
        -b "$COOKIE_JAR" \
        "${UNIFI_HOST}/api/s/${SITE}/stat/device")
fi

echo
echo "Infrastructure Devices"
echo "======================"

echo "$DEVICES" | jq -r '
.data[] |
[
    (.name // .hostname // "unknown"),
    (.ip // "unknown"),
    .mac,
    .type,
    .model
] | @tsv' |
column -t -s $'\t'

echo
echo "Testing device endpoints..."
echo "==========================="

for endpoint in \
  "/api/s/${SITE}/stat/device" \
  "/proxy/network/api/s/${SITE}/stat/device" \
  "/proxy/network/api/s/${SITE}/rest/device"
do
  echo
  echo "=== $endpoint ==="

  curl -sk \
    -b "$COOKIE_JAR" \
    "${UNIFI_HOST}${endpoint}" | head -c 200

  echo
done
 
echo "check if endpoints are updateable"
echo "================================="
echo

DEVICE_ID="6a2915d03975d15367505f45"

curl -sk -i \
  -b "$COOKIE_JAR" \
  -H "Content-Type: application/json" \
  -X PUT \
  "${UNIFI_HOST}/api/s/${SITE}/rest/device/${DEVICE_ID}" \
  -d '{
        "port_overrides":[
          {
            "port_idx":3,
            "poe_mode":"off"
          }
        ]
      }'
```

## Configure

Copy or edit `config.yaml`. At minimum set:

- `setups.<rig>.camera.ip` and `setups.<rig>.camera.switch_port`.
- `setups.<rig>.microcontroller.ip` and `setups.<rig>.microcontroller.port`.
- `network.unifi.host`, `network.unifi.username`, `network.unifi.password`.
- `network.camera_switch_mac` to the MAC of your PoE switch.

The rigs in the checked-in file (`rig1`, `rig2`, `rig3`) map camera IPs
`192.168.1.11-13` to microcontroller IPs `192.168.1.101-103` and switch ports
1 to 6. See [configuration](configuration.md) for every field and the filename
rules the tools depend on.

## First capture

With the config set and the camera cabled to the switch, run one capture:

```bash
python3 main.py rig1 -c default default
```

The CLI powers the camera's PoE port on and waits 10 s for it to boot, opens
the camera and microcontroller, wipes the lens, then for each `-c` pair sets the
lights, loads the camera preset, flushes the frame buffer so auto-exposure and
white balance settle, and saves one image. When the run ends it turns the LEDs
off, closes the camera, and powers the PoE port off.

Images land under `<output_path>/images/YYYY-MM-DD/`. The default output path is
`/home/aau/lotus-data/`. Pass `--output_path` to write elsewhere:

```bash
python3 main.py rig1 -c default default --output_path ~/lotus-data/
```

Useful options:

- `--disable_camera` and `--disable_microcontroller` skip those devices. The
  PoE power-off step still talks to the UniFi controller, so it must be
  reachable even in a dry run.
- `--log_level` sets verbosity (`debug`, `info`, `warning`, `error`, `critical`).
- `--capture_delay` inserts a delay in seconds between captures.
- `--config` points at a different config file.

Check that a file matching
`YYYYMMDD-HHMMSS_rig1_default_default.png` exists in today's folder. If the
camera or microcontroller does not respond, the run logs the failure and exits
non-zero; see [operations](operations.md) for the event catalog and
troubleshooting.

## GUI

For interactive work, `gui_capture.py` builds a sequence of steps and runs them
through the same controller:

```bash
python3 gui_capture.py
```

Manual LED steps are written as `manual-<led1>-<led2>-<led3>`, and each run is
saved under a session subdirectory.

## Next steps

- [configuration](configuration.md) for `config.yaml`.
- [operations](operations.md) for the scheduled service and logs.
- [firmware](firmware.md) to build and flash the microcontroller.
- [tools_overview](tools_overview.md) to process captured images.
- [architecture](architecture.md) for the call flow and object model.
