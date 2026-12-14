# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt /client/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /client/requirements.txt
COPY probe.py /client/probe.py
USER 10001:10001
ENTRYPOINT ["python", "/client/probe.py"]
