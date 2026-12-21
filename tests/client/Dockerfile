# syntax=docker/dockerfile:1
FROM python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt /client/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /client/requirements.txt
COPY probe.py /client/probe.py
USER 10001:10001
ENTRYPOINT ["python", "/client/probe.py"]
