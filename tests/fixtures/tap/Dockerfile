# TAP sidecar image (compose test stack only). Standard library only; no dependencies.
# digest-pinned (S9 supply chain)
FROM python:3.12-slim@sha256:4840d514c583a4d3d8cad3940e68dee6f0f6f3635c12fcd0a3d74c21a5b93a54
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY tap.py /tap/tap.py
USER 65534:65534
CMD ["python", "/tap/tap.py"]
