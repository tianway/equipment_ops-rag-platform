FROM python:3.11-slim-bookworm

ARG MINERU_VERSION=3.4.4
ARG MINERU_WHEEL_SHA256=d4d678539782a7683d998e2914a52d96b5720676ce65658b29666b1f4d9dfd13

RUN apt-get update \
    && apt-get install --no-install-recommends -y \
        curl \
        fonts-noto-cjk \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN python -m pip download --no-deps --dest /tmp "mineru==${MINERU_VERSION}" \
    && echo "${MINERU_WHEEL_SHA256}  /tmp/mineru-${MINERU_VERSION}-py3-none-any.whl" \
        | sha256sum --check --strict \
    && python -m pip install --no-cache-dir "/tmp/mineru-${MINERU_VERSION}-py3-none-any.whl[pipeline]" \
    && rm -f "/tmp/mineru-${MINERU_VERSION}-py3-none-any.whl"

ENV MINERU_MODEL_SOURCE=local \
    MINERU_TOOLS_CONFIG_JSON=/etc/mineru/mineru.json \
    MINERU_TABLE_MERGE_ENABLE=0 \
    MINERU_API_MAX_CONCURRENT_REQUESTS=1 \
    MINERU_API_OUTPUT_ROOT=/var/lib/mineru/output \
    MINERU_API_ENABLE_FASTAPI_DOCS=0

EXPOSE 8000

ENTRYPOINT ["mineru-api"]
CMD ["--host", "0.0.0.0", "--port", "8000", "--backend", "pipeline"]
