FROM ghcr.io/home-assistant/base:3.24

# Both supported architectures provide the packaged ADB binary and mDNS module.
RUN apk add --no-cache android-tools bash python3 py3-zeroconf

COPY bridge.py /bridge.py
COPY run.sh /run.sh
RUN chmod a+x /run.sh

CMD [ "/run.sh" ]
