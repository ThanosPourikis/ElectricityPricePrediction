#!/bin/sh
# `colab` in the jobs image. The CLI stores its login with `keyring`: the only file of it that is
# kept, on the volume colab-login. Everything else it writes (the history and the logs, which have
# the inputs of a forecast) goes under HOME, which is a tmpfs.
export PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring
export XDG_DATA_HOME=/var/lib/colab-login
exec /opt/colab/bin/colab "$@"
