FROM vinted-bot
RUN apt-get update && apt-get install -y --no-install-recommends xvfb x11vnc novnc websockify fluxbox xdotool \
    && apt-get clean
COPY start.sh /start.sh
CMD ["sh", "/start.sh"]
