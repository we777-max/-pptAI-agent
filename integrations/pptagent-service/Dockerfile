FROM node:22-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PYTHONPATH=/opt/PPTAgent/skills/pptagent/scripts

ARG PPTAGENT_REPOSITORY=https://github.com/icip-cas/PPTAgent.git
ARG PPTAGENT_REF=main

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    set -eux; \
    rm -f /etc/apt/apt.conf.d/docker-clean; \
    sed -i 's|http://deb.debian.org|https://mirrors.aliyun.com|g' \
      /etc/apt/sources.list.d/debian.sources; \
    printf 'Acquire::Retries "5";\nAcquire::http::Timeout "120";\nAcquire::https::Timeout "120";\n' \
      > /etc/apt/apt.conf.d/80-pptagent-retries; \
    apt-get update; \
    attempt=1; \
    until apt-get install -y --fix-missing --no-install-recommends \
      git python3 python3-venv libreoffice-impress fonts-noto-cjk chromium; do \
      if [ "$attempt" -ge 5 ]; then exit 1; fi; \
      attempt=$((attempt + 1)); \
      echo "APT install retry ${attempt}/5"; \
      dpkg --configure -a || true; \
      apt-get update; \
      sleep 5; \
    done

RUN python3 -m venv /opt/venv \
    && git clone --depth 1 --branch "$PPTAGENT_REF" "$PPTAGENT_REPOSITORY" /opt/PPTAgent

WORKDIR /opt/PPTAgent/skills/pptagent
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    pip install \
      "fastapi>=0.115,<1" \
      "uvicorn[standard]>=0.30,<1" \
      "playwright==1.62.0" \
      "PyYAML>=6" \
      "Pillow>=10" \
      "PyMuPDF>=1.24.3" \
      "python-pptx>=1.0,<2"

RUN chmod -R a+rX /opt/PPTAgent

COPY integrations/pptagent-service/app.py /service/app.py
RUN mkdir -p /data && useradd --create-home --uid 10001 pptagent \
    && chown -R pptagent:pptagent /data /service

USER pptagent
WORKDIR /service
EXPOSE 8091
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8091"]
