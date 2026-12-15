#!/bin/sh
# One visible Chrome with a saved profile: the owner signs in over noVNC, drafts attach to it on port 9222.
set -eu
rm -f /tmp/.X99-lock
Xvfb :99 -screen 0 1366x900x24 -nolisten tcp &
export DISPLAY=:99
sleep 1
fluxbox >/dev/null 2>&1 &
x11vnc -display :99 -localhost -nopw -forever -shared -quiet &
websockify --web /usr/share/novnc 6080 localhost:5900 >/dev/null 2>&1 &
(cd /app && while true; do python -u vinted_seller.py || true; echo "seller exited, restarting in 5 s"; sleep 5; done) &
# eBay refuses this server and WARP, and headless Chrome even from a home IP: always a visible Chrome through the owner's phone.
(while true; do
  rm -f /data/ebay-profile/SingletonLock
  google-chrome --user-data-dir=/data/ebay-profile --no-first-run --no-default-browser-check --no-sandbox \
    --remote-debugging-address=127.0.0.1 --remote-debugging-port=9223 --window-size=1366,900 \
    --proxy-server=http://127.0.0.1:1056 https://www.ebay.co.uk/ || true
  sleep 5
done) &
# /data/chrome-proxy (written only while signing in) sends Chrome through the owner's phone for a UK address.
while true; do
  rm -f /data/profile/SingletonLock
  google-chrome --user-data-dir=/data/profile --no-first-run --no-default-browser-check --no-sandbox \
    --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 --window-size=1366,900 --start-maximized $(cat /data/chrome-proxy 2>/dev/null) \
    https://www.vinted.co.uk/ || true
  sleep 2
done
