#!/bin/bash
SSID="NixieSetup"
IP="10.42.0.1"

DATE_COMMAND="date +%Y%m%dT%H:%M:%S"

log()
{
    printf '[%s]: %s\n' "$($DATE_COMMAND)" "$*"
}


# kill any old hotspot
log "deleteing old wifi hotspot..."
nmcli connection delete Hotspot

# forget all wifi networks
log "forgetting all wifi networks.."
nmcli connection delete $(nmcli -t -f NAME,TYPE,DEVICE connection show | awk -F: '$2=="wifi" || $2=="802-11-wireless" || $3=="wlan0" {print $1}')

log "creating shared dnsmasq for captive portal"
mkdir -p /etc/NetworkManager/dnsmasq-shared.d
echo 'address=/#/10.42.0.1' | tee /etc/NetworkManager/dnsmasq-shared.d/captive.conf
# Start hotspot
log "creating hotspot."
nmcli device wifi hotspot ifname wlan0 ssid "$SSID"
nmcli connection modify Hotspot remove wifi-sec remove 802-1x
nmcli connection up Hotspot

# Wait for it
sleep 10

# HTTP redirect
log "http redirect to make captive portal work"
iptables -t nat -F PREROUTING
iptables -t nat -A PREROUTING -i wlan0 -p tcp --dport 80 -j DNAT --to-destination $IP:80
iptables -t nat -A PREROUTING -i wlan0 -p tcp --dport 443 -j DNAT --to-destination $IP:80

log "Captive portal ready. Connect to $SSID and the page should pop up."
