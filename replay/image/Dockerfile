# The replay image (plan Phase 11; DEFINITIONS.md section 8, "Sample").
#
# One image serves the run's eligibility check, the scorer's test runs
# (replay/score.py DockerExecutor) and the agent's container, so what an arm
# run needs is here: the Claude Code CLI (`claude`, run by the arm as the
# harness-probe's run-probe.sh runs it), git, Python 3.12, Node and npm, a Rust
# toolchain, Poetry, and the tools the harness-probe sandbox needs (bubblewrap,
# socat). The run uses it ONLY by the digest replay/image.lock pins, so what a
# run executes is fixed by the evaluator commit, not by this file: a rebuild
# from this file is a new image, and code refuses it until the lock names it.
#
# Every download is pinned: the base by its index digest (ubuntu
# noble-20261110), Node and rustup by sha256, the Rust toolchain and Claude
# Code by version, Python packages by sha256 (--require-hashes). Every pinned
# version is at least 14 days old when chosen. The dates below were read on
# 2026-12-17 (this file was first committed that day); each line names the
# command that re-derives it:
#   ubuntu noble-20261110 digest sha256:73b99939...c4d6a8, pushed 2026-11-16 (the one FROM pins):
#     curl -s https://hub.docker.com/v2/repositories/library/ubuntu/tags/noble-20261110
#   Node v22.23.5, 2026-11-11:
#     curl -s https://nodejs.org/dist/index.json | jq '.[] | select(.version=="v22.23.5") | .date'
#   rustup 1.29.3, 2026-11-03 (its archive's Last-Modified; the .sha256 beside it is RUSTUP_SHA256):
#     curl -sI https://static.rust-lang.org/rustup/archive/1.29.3/x86_64-unknown-linux-gnu/rustup-init
#   Rust 1.100.1, 2026-11-27:
#     curl -s https://static.rust-lang.org/dist/channel-rust-1.100.1.toml | grep -m1 '^date'
#   Claude Code 2.1.335, 2026-12-02:
#     npm view @anthropic-ai/claude-code@2.1.335 time --json | jq '."2.1.335"'
#   the 52 PyPI pins in test-requirements.txt and ci/poetry-requirements.txt, latest 2026-11-23:
#     curl -s https://pypi.org/pypi/<name>/<version>/json | jq '.urls[].upload_time'
# all on or before 2026-12-03. apt packages come from the
# base's Ubuntu archive at build time and are not pinned by version: the
# image digest is what pins them.
#
# Build context: the repository root (.github/workflows/image.yml):
#   docker build -f replay/image/Dockerfile .
FROM ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8

ARG NODE_VERSION=22.23.5
ARG NODE_SHA256=cdeb8670a0c81f51b4dc4ac61919f9b1ad917b304bf8221eb939570663d240f8
ARG RUSTUP_VERSION=1.29.3
ARG RUSTUP_SHA256=b1c8cb14e30889e7e2999e6b69e62d9e9b9ffc0f4df8180564d306d9680e6c55
ARG RUST_TOOLCHAIN=1.100.1
ARG CLAUDE_CODE_VERSION=2.1.335

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    RUSTUP_HOME=/opt/rustup \
    CARGO_HOME=/opt/cargo \
    DISABLE_AUTOUPDATER=1 \
    PYTHONDONTWRITEBYTECODE=1

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      bash bubblewrap build-essential ca-certificates curl git jq libssl-dev \
      pkg-config python3 python3-venv ripgrep socat xz-utils \
 && rm -rf /var/lib/apt/lists/* \
 && python3 --version | grep -q '^Python 3\.12\.'

# Node and npm, from the official tarball, checked against its sha256.
RUN curl -fsSLo /tmp/node.tar.xz "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" \
 && echo "${NODE_SHA256}  /tmp/node.tar.xz" | sha256sum -c - \
 && tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 --no-same-owner \
 && rm /tmp/node.tar.xz \
 && node --version | grep -qx "v${NODE_VERSION}"

# The Claude Code CLI at a pinned version (npm checks the registry's integrity
# hash for it), with its auto-updater off (DISABLE_AUTOUPDATER above).
RUN npm install -g --no-fund --no-audit "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
 && npm cache clean --force \
 && claude --version | grep -q "${CLAUDE_CODE_VERSION}"

# Rust, through rustup-init checked against its sha256, at a pinned toolchain.
RUN curl -fsSLo /tmp/rustup-init "https://static.rust-lang.org/rustup/archive/${RUSTUP_VERSION}/x86_64-unknown-linux-gnu/rustup-init" \
 && echo "${RUSTUP_SHA256}  /tmp/rustup-init" | sha256sum -c - \
 && chmod +x /tmp/rustup-init \
 && /tmp/rustup-init -y --no-modify-path --profile minimal --default-toolchain "${RUST_TOOLCHAIN}" \
      --component clippy --component rustfmt \
 && rm /tmp/rustup-init \
 && chmod -R a+rwX /opt/rustup /opt/cargo \
 && /opt/cargo/bin/cargo --version

# Poetry, exactly as this repository's CI installs it (every file hash-pinned,
# wheels only), in a virtualenv of its own.
COPY ci/poetry-requirements.txt /opt/replay-image/poetry-requirements.txt
RUN python3 -m venv /opt/poetry \
 && /opt/poetry/bin/python -m pip install --no-cache-dir --disable-pip-version-check \
      --require-hashes --only-binary=:all: -r /opt/replay-image/poetry-requirements.txt \
 && ln -s /opt/poetry/bin/poetry /usr/local/bin/poetry \
 && poetry --version

# The interpreter the scorer's test runs use (`python3` on PATH): pytest and
# pyyaml, hash-pinned.
COPY replay/image/test-requirements.txt /opt/replay-image/test-requirements.txt
RUN python3 -m venv /opt/replay-venv \
 && /opt/replay-venv/bin/python -m pip install --no-cache-dir --disable-pip-version-check \
      --require-hashes --only-binary=:all: -r /opt/replay-image/test-requirements.txt \
 && /opt/replay-venv/bin/python -m pytest --version

ENV PATH=/opt/replay-venv/bin:/opt/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# A non-root user. The base image's `ubuntu` user holds uid 1000; it is
# replaced so the replay user has it.
RUN userdel -r ubuntu 2>/dev/null || true \
 && useradd --create-home --uid 1000 --shell /bin/bash replay \
 && mkdir -p /work && chown replay:replay /work
USER replay
WORKDIR /work
