FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
COPY __init__.py shop.py index.html /app/lab/
COPY images /app/lab/images
WORKDIR /app
USER 65534:65534
# Listens on all container interfaces; compose publishes it on 127.0.0.1 only.
ENV VALKEEP_LAB_BIND=0.0.0.0 PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "lab.shop"]
