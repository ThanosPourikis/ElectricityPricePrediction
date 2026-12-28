# The one-shot services of docker-compose.yaml in this folder, which have the files that
# deploy/docker-compose.yml mounts from the checkout. The images are those of that file.
FROM ghcr.io/amacneil/dbmate:2.39.0@sha256:cf738768465232029c7f74bf0512f8e7d3a50e074ee59dcdc36843b5916b46a4 AS migrate
COPY db /db

# /secret takes the volume of the jobs' password: an empty volume copies this owner.
FROM postgres:19.0@sha256:a3b48114862b375a73475637947e96ac529f8833eb805f85e9b3c7257e5f03e8 AS role
RUN install -d -m 755 /secret
COPY --chmod=755 deploy/coolify/role.sh deploy/set-jobs-password.sh /usr/local/bin/
ENTRYPOINT ["role.sh"]
CMD []
