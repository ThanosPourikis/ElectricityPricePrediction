#!/bin/sh
# Start the SSH server of the forecast worker. The host key stays on the volume, so that the jobs
# know the desktop again after an update.
set -eu
key=/var/lib/epp/ssh_host_ed25519_key
[ -f "$key" ] || ssh-keygen -q -t ed25519 -N '' -C epp-desktop -f "$key"
printf '%s\n' "$EPP_JOBS_PUBLIC_KEY" > /tmp/authorized_keys
ssh-keygen -lf "$key.pub"
exec /usr/sbin/sshd -D -e
