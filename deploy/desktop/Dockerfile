# An SSH server that only runs the forecast worker, for EPP_FORECAST_ON=desktop (DEC-067). It adds
# the server to the GPU image of the jobs: build that first (make jobs-build TORCH=gpu).
FROM epp-jobs-gpu:local
USER root
# The host keys of the package would be the same in every container: start.sh makes one.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends openssh-server \
    && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_*
COPY --chmod=644 deploy/desktop/sshd_config /etc/ssh/sshd_config
COPY --chmod=755 deploy/desktop/start.sh /usr/local/bin/start-worker-sshd
USER 10001:10001
CMD ["start-worker-sshd"]
