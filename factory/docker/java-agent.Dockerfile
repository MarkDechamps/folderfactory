# Agent image for Java projects: Claude Code on top of the Java 25 + Playwright runner image.
FROM fx-java-runner:dev
USER root
RUN npm install -g @anthropic-ai/claude-code && npm cache clean --force
ENV HOME=/home/agent CLAUDE_CONFIG_DIR=/home/agent/.claude-run DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
# Maven with a short output: the agent's context keeps the result, not the build log.
COPY mvn-brief /usr/local/bin/mvn-brief
WORKDIR /work
