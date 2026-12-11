# Test runner for Java 25 / Maven projects with Playwright-for-Java tests.
# Maven itself comes from the project's wrapper (./mvnw) through the proxy; browsers are baked in.
FROM eclipse-temurin:25-jdk-noble AS jdk
FROM mcr.microsoft.com/playwright:v1.49.1-noble
COPY --from=jdk /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk PATH=/opt/java/openjdk/bin:$PATH \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
WORKDIR /work
