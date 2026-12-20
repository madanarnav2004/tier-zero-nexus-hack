FROM python:3.13-slim
WORKDIR /srv
COPY *.py pricing.json needle-run.json ./
COPY web ./web
RUN mkdir /srv/snapshots && chown 65534:65534 /srv/snapshots
USER 65534:65534
CMD ["python3", "-IB", "hosted.py"]
