# 生产镜像：一个容器同时提供接口和前端页面。在 GitHub Actions 里构建，打成 tar 传到 ECS（ECS 上不构建）。
# reference/（原版代码，只给测试用）不进镜像，见 .dockerignore。

FROM node:24-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim AS py
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app/server
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/venv
COPY server/pyproject.toml server/uv.lock server/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.12-slim
# MALLOC_*：大块内存（argon2 每次 19 MiB）总是 mmap、用完立刻还给系统，arena 最多 2 个，容器内存不会只涨不落
ENV TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 MALLOC_MMAP_THRESHOLD_=131072 \
    PATH=/app/venv/bin:$PATH WEB_DIST=/app/web TEMPLATES_DIR=/app/templates
# poppler-utils：电子发票识别用 pdftotext、pdfimages（app/invoice.py；二维码用 Python 包 zxing-cpp，不要系统库）
# poppler-data：中文字体不嵌入的 PDF（12306 铁路电子客票，Adobe-GB1）要靠它的 CMap 才读得出中文（PR-R）。
#   poppler-utils 只是「推荐」它，--no-install-recommends 不会带上，要单独写
# fonts-wqy-microhei：发票打印版 PDF 上的中文标注，嵌进 PDF（PR-Y，app/export/invoice_print.py）
RUN ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime && echo Asia/Shanghai > /etc/timezone \
    && apt-get update -q && apt-get install -y -q --no-install-recommends poppler-utils poppler-data fonts-wqy-microhei \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 1000 app && useradd -u 1000 -g app -M -d /app -s /usr/sbin/nologin app
COPY --from=py /app/venv /app/venv
COPY server/app /app/server/app
COPY server/migrations /app/server/migrations
COPY templates /app/templates
COPY --from=web /src/web/dist /app/web
WORKDIR /app/server
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"
# 只信 Caddy 给的 X-Forwarded-For：Caddy 在 yuanhui_edge 上的固定地址是 172.30.0.2（ECS 上 docker network inspect yuanhui_edge 核对过）
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-server-header", "--proxy-headers", "--forwarded-allow-ips", "172.30.0.2"]
