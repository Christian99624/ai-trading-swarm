# ML trainer (docs/ml-rl-plan.md): the backend image plus LightGBM, scikit-learn and pyarrow.
# Stage 5 adds the `rl` extra (Gymnasium, Stable-Baselines3) on top of a CPU-only PyTorch wheel.
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv
WORKDIR /app
COPY pyproject.toml uv.lock alembic.ini ./
COPY packages ./packages
RUN uv sync --frozen --no-dev --extra ml
COPY services ./services
ENV PATH="/app/.venv/bin:$PATH"
CMD ["python", "-c", "import lightgbm, sklearn, pyarrow; print('ml-trainer ok')"]
