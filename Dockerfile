FROM python:3.11-alpine

ENV PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    DATA_DIR=/app/data \
    HLS_DIR=/app/hls

# 只装必要运行依赖：ffmpeg 负责无转码切片，nodejs 供 streamget 解析抖音页面使用
RUN apk add --no-cache \
      ffmpeg \
      nodejs \
      curl \
      ca-certificates \
      tzdata \
    && mkdir -p /app/data /app/hls

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# 本地内置 hls.js，避免运行时依赖公网 CDN
RUN curl -fsSL https://cdn.jsdelivr.net/npm/hls.js@1.5.20/dist/hls.min.js \
      -o /app/app/static/hls.min.js

COPY config.example.json ./config.example.json

EXPOSE 8000

# info 级别输出启动/业务日志到标准输出（容器日志页可见），关闭高频访问日志避免刷屏
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "info", "--no-access-log"]
