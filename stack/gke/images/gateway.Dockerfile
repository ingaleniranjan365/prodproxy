# match-gateway: Java 21 + the OpenTelemetry Java agent. Built from slm-lab/gateway.
FROM maven:3.9.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -q -B dependency:go-offline
COPY src src
RUN mvn -q -B -DskipTests package

FROM eclipse-temurin:21-jre-noble
ARG OTEL_JAVAAGENT_VERSION=2.33.1
WORKDIR /app
ADD https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/v${OTEL_JAVAAGENT_VERSION}/opentelemetry-javaagent.jar /app/otel.jar
COPY --from=build /src/target/match-gateway-0.1.0.jar /app/app.jar
COPY otel-agent.properties /app/otel-agent.properties
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod 0444 /app/otel.jar && chmod 0555 /app/entrypoint.sh
USER 10001
ENV JAVA_OPTS="-Xms128m -Xmx384m -XX:+UseG1GC" BIND=0.0.0.0
EXPOSE 8085
ENTRYPOINT ["/app/entrypoint.sh"]
