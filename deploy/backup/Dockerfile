# Backup tool image: PostgreSQL client and server programs of the same major
# version as the database, plus rclone and one script. Build context: deploy/backup.
FROM postgres:18
COPY --from=rclone/rclone:1.76.0 /usr/local/bin/rclone /usr/local/bin/rclone
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl jq \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o postgres -g postgres /work /data
COPY --chmod=0755 dbbackup facts.sql /usr/local/lib/dbbackup/
RUN ln -s /usr/local/lib/dbbackup/dbbackup /usr/local/bin/dbbackup
USER 999:999
ENTRYPOINT ["dbbackup"]
CMD ["backup"]
