FROM rust:1.99-slim-bookworm AS builder
WORKDIR /src

COPY Cargo.toml Cargo.lock ./
COPY llm-gateway/Cargo.toml llm-gateway/Cargo.toml
COPY voice-gateway/Cargo.toml voice-gateway/Cargo.toml
COPY llm-gateway/src llm-gateway/src
COPY voice-gateway/src voice-gateway/src

RUN cargo build --locked --release -p llm-gateway

FROM debian:bookworm-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /src/target/release/llm-gateway /usr/local/bin/llm-gateway

EXPOSE 11434
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:11434/healthz || exit 1

ENTRYPOINT ["/usr/local/bin/llm-gateway"]
