# TAP sidecar image (compose test stack only). Standard library only; no dependencies.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY tap.py /tap/tap.py
USER 65534:65534
CMD ["python", "/tap/tap.py"]
