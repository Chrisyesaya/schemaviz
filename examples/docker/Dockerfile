# Runs the SchemaViz command line. Build it from the root of the repository:
#   docker build -f examples/docker/Dockerfile -t schemaviz .
FROM python:3.13-slim
COPY . /src
RUN pip install --no-cache-dir "/src[postgres,mysql,mssql]" && rm -rf /src \
    && useradd --create-home app
USER app
WORKDIR /work
ENTRYPOINT ["schemaviz"]
