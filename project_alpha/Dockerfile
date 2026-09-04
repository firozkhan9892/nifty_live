# Project Alpha — Railway build (Telegram control bot worker)
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install the package with the extras needed by the dashboard + bot.
# news = feedparser + vaderSentiment (news sentiment feature used by the dashboard)
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --upgrade pip \
    && pip install ".[notifications,market,news]"

# Build-time proof that `pip install .` actually installed the project, that the
# `alpha` console script exists on PATH, and that runtime deps import cleanly.
RUN python -m alpha version \
    && alpha version \
    && python -c "import feedparser, vaderSentiment"

# Long-polling bot. Requires TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID env vars,
# otherwise it exits 1 and Railway will restart it.
# Use the module entrypoint (python -m alpha) so it is independent of console-script PATH.
CMD ["python", "-m", "alpha", "--mode", "paper", "telegram-bot"]
