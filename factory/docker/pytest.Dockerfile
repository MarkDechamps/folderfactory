# Runner image for the toy Python demo: pytest only, no network needed at test time.
FROM python:3.12-slim
RUN pip install --no-cache-dir pytest
WORKDIR /work
