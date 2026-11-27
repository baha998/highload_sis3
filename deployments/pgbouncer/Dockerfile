FROM postgres:17
RUN apt-get update && apt-get install -y --no-install-recommends pgbouncer && rm -rf /var/lib/apt/lists/*
ENTRYPOINT ["pgbouncer"]
