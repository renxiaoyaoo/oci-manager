FROM python:3.13-slim

ARG TARGETARCH
ARG OCI_TERRAFORM_PROVIDER_VERSION=9.14.0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl unzip \
    && build_arch="${TARGETARCH:-$(dpkg --print-architecture)}" \
    && case "$build_arch" in amd64|arm64) provider_arch="$build_arch" ;; *) echo "Unsupported architecture: $build_arch" >&2; exit 1 ;; esac \
    && provider_file="terraform-provider-oci_${OCI_TERRAFORM_PROVIDER_VERSION}_linux_${provider_arch}.zip" \
    && provider_base="https://releases.hashicorp.com/terraform-provider-oci/${OCI_TERRAFORM_PROVIDER_VERSION}" \
    && curl -fsSLo "/tmp/${provider_file}" "${provider_base}/${provider_file}" \
    && curl -fsSLo /tmp/provider_SHA256SUMS "${provider_base}/terraform-provider-oci_${OCI_TERRAFORM_PROVIDER_VERSION}_SHA256SUMS" \
    && cd /tmp \
    && grep "  ${provider_file}$" provider_SHA256SUMS | sha256sum -c - \
    && unzip -q "${provider_file}" \
    && install -m 0755 "terraform-provider-oci_v${OCI_TERRAFORM_PROVIDER_VERSION}" /usr/local/bin/terraform-provider-oci \
    && rm -f "/tmp/${provider_file}" /tmp/provider_SHA256SUMS "/tmp/terraform-provider-oci_v${OCI_TERRAFORM_PROVIDER_VERSION}" \
    && apt-get purge -y --auto-remove curl unzip \
    && rm -rf /var/lib/apt/lists/* \
    && addgroup --system app \
    && adduser --system --ingroup app app

COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY app ./app

RUN mkdir -p /data && chown -R app:app /app /data

USER app

EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('APP_PORT', '8787') + '/health', timeout=3)"

CMD ["python", "-m", "app.run"]
