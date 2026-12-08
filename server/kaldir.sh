#!/bin/bash
# Emir Defteri toplayıcısını ve HTTPS'i (Caddy) kaldırır. momentum-bot'a dokunmaz.
systemctl disable --now defter >/dev/null 2>&1
rm -f /etc/systemd/system/defter.service
systemctl daemon-reload
rm -rf /opt/defter
systemctl disable --now caddy >/dev/null 2>&1
DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq caddy >/dev/null 2>&1
echo
systemctl is-active --quiet defter && echo "Toplayıcı: HALA CALISIYOR" || echo "Toplayıcı: KALDIRILDI"
command -v caddy >/dev/null && echo "Caddy: HALA KURULU" || echo "Caddy: KALDIRILDI"
systemctl is-active --quiet momentum-bot && echo "Momentum botu: ÇALIŞIYOR (dokunulmadı)" || echo "Momentum botu: CALISMIYOR - kontrol et"
free -m | awk '/Mem:/{print "Bos bellek: "$7" MB"}'
echo "BITTI"
