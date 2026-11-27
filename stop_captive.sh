#!/bin/bash
DATE_COMMAND="date +%Y%m%dT%H:%M:%S"

log()
{
    printf '[%s]: %s\n' "$($DATE_COMMAND)" "$*"
}


log "Stopping captive portal..."
rm /etc/NetworkManager/dnsmasq-shared.d/captive.conf
iptables -t nat -F PREROUTING
nmcli con down Hotspot
nmcli con delete Hotspot

