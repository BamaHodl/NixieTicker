tee /etc/systemd/system/nixie-setup.service > /dev/null << 'EOF'
[Unit]
Description=Nixie IoT Setup Portal
After=network.target NetworkManager.service

[Service]
Type=simple
User=root
WorkingDirectory=/home/nixie
ExecStart=/usr/bin/python3 /home/nixie/config_portal.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable nixie-setup.service
