FROM python:3.11-slim
WORKDIR /app
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY . .
RUN pip install --upgrade pip && pip install -e .

EXPOSE 8080
CMD ["darbotdb-api"]
