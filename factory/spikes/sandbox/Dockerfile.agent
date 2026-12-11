# Agent image (spike): Claude Code, non-root, clean home.
FROM node:22-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/* \
 && npm install -g @anthropic-ai/claude-code && npm cache clean --force
RUN useradd -m -u 1001 agent
USER agent
ENV HOME=/home/agent CLAUDE_CONFIG_DIR=/home/agent/.claude-run DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
WORKDIR /work
