# The review console as a container. It replays the recorded model answers (no model, no key, no network calls)
# and keeps reviews and uploads in /tmp, so the image runs with a read-only root file system.
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /root/.cache
COPY samples ./samples
COPY evals/cassettes ./evals/cassettes
ENV PLCLENS_SAMPLES=/app/samples \
    PLCLENS_CASSETTES=/app/evals/cassettes \
    PLCLENS_REPLAY_ONLY=1 \
    PLCLENS_VAR=/tmp/plclens \
    PYTHONDONTWRITEBYTECODE=1
USER nobody
EXPOSE 8077
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8077/healthz',timeout=2).status==200 else 1)"
CMD ["uvicorn", "plclens.web:app", "--host", "0.0.0.0", "--port", "8077", "--proxy-headers"]
