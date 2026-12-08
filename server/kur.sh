#!/bin/bash
# Emir Defteri toplayıcısını kurar: 7/24 emir defteri geçmişi + HTTPS API.
# momentum-bot servisine dokunmaz. Tekrar çalıştırmak güvenlidir (günceller).
set -e
REPO=https://raw.githubusercontent.com/batuhanmanav-art/canli-emir-defteri/main/server
DIR=/opt/defter
IP=$(curl -fsS4 https://api.ipify.org || hostname -I | awk '{print $1}')
HOST="$(echo "$IP" | tr . -).sslip.io"

echo "==> Paketler kuruluyor (python3-venv, caddy)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq python3 python3-venv curl caddy >/dev/null

echo "==> Toplayıcı indiriliyor..."
mkdir -p $DIR/veri
curl -fsSL "$REPO/defter_toplayici.py" -o $DIR/defter_toplayici.py
[ -x $DIR/venv/bin/python ] || python3 -m venv $DIR/venv
$DIR/venv/bin/pip install -q --upgrade pip >/dev/null
$DIR/venv/bin/pip install -q "websockets==12.0" >/dev/null

echo "==> Servis kuruluyor..."
cat > /etc/systemd/system/defter.service <<EOF
[Unit]
Description=Emir Defteri toplayicisi
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=$DIR/venv/bin/python -u $DIR/defter_toplayici.py
WorkingDirectory=$DIR
Restart=always
RestartSec=5
MemoryMax=150M

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable defter >/dev/null 2>&1
systemctl restart defter

echo "==> HTTPS ayarlanıyor ($HOST)..."
if [ -f /etc/caddy/Caddyfile ] && ! grep -q "sslip.io" /etc/caddy/Caddyfile; then
  cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.yedek.$(date +%s)
fi
cat > /etc/caddy/Caddyfile <<EOF
$HOST {
	encode gzip
	reverse_proxy 127.0.0.1:8090
}
EOF
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
fi
systemctl enable caddy >/dev/null 2>&1
systemctl restart caddy

echo "==> Kontrol ediliyor (sertifika 1 dk sürebilir)..."
sleep 8
OK=0
for i in $(seq 1 12); do
  if curl -fsS "https://$HOST/api/durum" >/dev/null 2>&1; then OK=1; break; fi
  sleep 5
done
echo
systemctl is-active --quiet defter && echo "Toplayıcı: ÇALIŞIYOR" || echo "Toplayıcı: HATA (journalctl -u defter -n 30)"
systemctl is-active --quiet momentum-bot && echo "Momentum botu: ÇALIŞIYOR (dokunulmadı)" || true
if [ $OK = 1 ]; then
  echo "HTTPS: HAZIR -> https://$HOST/api/durum"
else
  echo "HTTPS: henüz hazır değil, 1-2 dk sonra şunu dene: curl https://$HOST/api/durum"
fi
echo "BITTI"
