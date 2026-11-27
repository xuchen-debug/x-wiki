FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=8080

WORKDIR /app

COPY pyproject.toml README.md ./
COPY xwiki ./xwiki
COPY vault ./vault
COPY xwiki.json ./

EXPOSE 8080

# --public：不发布、也不检索 80-Experiments/ 与 00-Inbox/
# 密钥通过环境变量注入：XWIKI_API_KEY（模型）、XWIKI_WEB_TOKEN（问答口令）
CMD ["python3", "-m", "xwiki", "serve", "--host", "0.0.0.0", "--public"]
