FROM vinted-bot
RUN apt-get update && apt-get install -y --no-install-recommends xvfb x11vnc novnc websockify fluxbox xdotool \
    && apt-get clean
# WebRTC skips Chrome's proxy and showed eBay the Berlin server address; the command-line flag is ignored, the policy is not.
RUN mkdir -p /etc/opt/chrome/policies/managed \
    && echo '{"WebRtcIPHandling": "disable_non_proxied_udp"}' > /etc/opt/chrome/policies/managed/webrtc.json
COPY start.sh /start.sh
CMD ["sh", "/start.sh"]
