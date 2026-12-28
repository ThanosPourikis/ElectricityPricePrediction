# The daily run on Coolify

Coolify clones the public repository and deploys `deploy/coolify/docker-compose.yaml` (DEC-054): Postgres, the migrations, the database login of the jobs, the scheduled jobs and the web server. It has what `make up` does, without `make` and without mounting files of the checkout. The jobs run on the CPU unless the models run elsewhere ([Where the forecast runs](#where-the-forecast-runs)). Checked against Coolify 4.7.13 and `coolify` CLI 1.11.0.

The web server listens on 127.0.0.1:8092 of the server only. Do not give any service a domain.

## Create the application

Run these where the `coolify` CLI is configured (`coolify context list`).

```sh
coolify server list                      # the UUID of the server
coolify project create --name epp        # the UUID of the project

SERVER=... PROJECT=...
coolify app create public --name epp \
    --server-uuid "$SERVER" --project-uuid "$PROJECT" --environment-name production \
    --git-repository https://github.com/ThanosPourikis/ElectricityPricePrediction --git-branch main \
    --build-pack dockercompose --base-directory /deploy/coolify --ports-exposes 8080 \
    --is-raw-compose-deployment-enabled \
    --include-source-commit-in-build \
    --inject-build-args-to-dockerfile=false
APP=...                                  # the UUID it printed
```

What the flags are for:

- `--base-directory /deploy/coolify`: Coolify reads `docker-compose.yaml` there, and the paths in it are relative to it.
- `--is-raw-compose-deployment-enabled`: Coolify runs the file as written. Without it, every variable (the passwords too) goes into every container, and the web server joins the network of the database.
- `--include-source-commit-in-build`: every stored forecast records the commit. Without it the build fails.
- `--inject-build-args-to-dockerfile=false`: otherwise every new commit invalidates the cached build steps, and each deployment installs torch again. The Dockerfile declares the one argument it needs.

## Set the passwords

Two random passwords, hex only, in a file that only you can read, so that they are on no command line. Both are for the containers only, not for the build.

```sh
(umask 077; printf 'POSTGRES_PASSWORD=%s\nEPP_JOBS_PASSWORD=%s\n' \
    "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > epp.env)
coolify app env sync "$APP" --file epp.env --build-time=false --is-literal
rm epp.env
coolify app env list "$APP"              # both are there
```

`POSTGRES_PASSWORD` is used when the database volume is empty. Changing it later does not change the password in the database. `EPP_JOBS_PASSWORD` is set again by every deployment. `EPP_EXPORT_WITH_ACTUALS` is `false` when not set: the HEnEx terms prohibit republishing their prices.

## Deploy, watch, stop

```sh
coolify deploy uuid "$APP"               # first deployment, and every redeployment
coolify app deployments list "$APP"
coolify app deployments logs "$APP"      # the latest deployment
coolify app logs "$APP" --service jobs -n 200
coolify app logs "$APP" --service web
coolify app stop "$APP"                  # the volumes stay; `coolify deploy uuid` starts it again
```

The first build installs torch and takes several minutes (4 minutes on a desktop with a warm cache). Pushing to `main` does not redeploy: run `coolify deploy uuid` again.

A redeployment keeps the volumes and runs the migrations and the login step again, which changes nothing when they are done. It stops the containers, a running job included. If that was the forecast, the catch-up (every 30 minutes from 10:15) makes it again. Do not redeploy between 10:00 and 13:00 Athens time: a forecast that finishes after 13:00 is not live and is never scored.

## Where the forecast runs

The setting is `EPP_FORECAST_ON`: `local` (the default, nothing to set up), `colab` or `desktop` (DEC-053, and the main README for what each sends where), or several of them in the order to try, such as `colab,desktop` (DEC-066). Change it and redeploy:

```sh
printf 'EPP_FORECAST_ON=colab\n' > forecast.env
coolify app env sync "$APP" --file forecast.env --build-time=false --is-literal
rm forecast.env
coolify deploy uuid "$APP"
```

Set up Colab or the desktop first. The commands below run on the server, after a deployment, with `APP` set to the UUID of the application.

### Colab

`colab` sends the inputs of the forecast, HEnEx prices among them, to Google. Sign in once; the login stays on the volume `colab-login`, unencrypted, through redeployments:

```sh
docker exec -it "$APP-jobs-1" colab sessions    # visit the printed URL and paste the code back
docker exec -it "$APP-jobs-1" colab logout      # removes the login
```

### Desktop

Set up the desktop as the main README says (the GPU image and the forced command in `authorized_keys`). The key is made on the volume the jobs read, so it is never in a variable, a log or a file of the server's users. Once, with `desktop` replaced by the name of the desktop:

```sh
in_secrets() { docker run --rm --user 0 -v "${APP}_jobs-secret:/secret" "$APP-jobs" sh -c "$1"; }
in_secrets 'ssh-keygen -q -t ed25519 -N "" -C epp-jobs -f /secret/desktop_ssh_key && chmod 644 /secret/desktop_ssh_key && cat /secret/desktop_ssh_key.pub'
in_secrets 'ssh-keyscan -t ed25519 desktop > /secret/desktop_known_hosts && ssh-keygen -lf /secret/desktop_known_hosts'
```

Add the printed public key to the desktop, and compare the fingerprint with the one on the desktop (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`). The key is world-readable on the volume, for the user of the jobs: only the jobs and the login step mount it. Then sync `EPP_FORECAST_SSH_HOST=user@desktop` with `EPP_FORECAST_ON=desktop`, with the same name as in the scan. If the name does not resolve inside a container, use the Tailscale IP address of the desktop in both.

## Load an existing database

Do this after the first deployment and before 10:00: an empty database gives no forecast. Make the dump on the machine that has the data (`make backup`, see the README). Its migrations must not be newer than those of the deployed commit. This replaces the database on the server, so check that it holds nothing you need.

```sh
SERVER_SSH=user@server
DUMP=path/to/epp-<UTC time>.dump
ssh "$SERVER_SSH" docker ps --filter "label=coolify.applicationUuid=$APP" --format '{{.Names}}'
DB=... JOBS=...                          # the db and jobs containers of that list

ssh "$SERVER_SSH" docker stop "$JOBS"
ssh "$SERVER_SSH" docker exec "$DB" dropdb -U epp --force epp
ssh "$SERVER_SSH" docker exec "$DB" createdb -U epp epp
# The migration that did this does not run again on a restored database.
ssh "$SERVER_SSH" "docker exec $DB psql -U epp -d epp -c 'REVOKE TEMPORARY ON DATABASE epp FROM PUBLIC'"
ssh "$SERVER_SSH" docker exec -i "$DB" pg_restore -U epp -d epp --exit-on-error --single-transaction < "$DUMP"
coolify deploy uuid "$APP"               # newer migrations, and the jobs start again
```

The role `epp_jobs` exists since the first deployment, and a dump carries its grants.

## Open the page

The server publishes the page on its loopback interface only. To reach it from the devices of your tailnet, run this once on the server (Tailscale asks to enable HTTPS certificates if they are off):

```sh
sudo tailscale serve --bg --https=8092 http://127.0.0.1:8092
tailscale serve status                   # the address: https://<server>.<tailnet>.ts.net:8092
sudo tailscale serve --https=8092 off    # to take it down
```

`serve` is reachable from the tailnet only. Do not use `tailscale funnel`, which is public. Without it, `ssh -L 8092:127.0.0.1:8092 user@server` and then http://127.0.0.1:8092 works too.

## Not set up

Backups of the database on the server, alerts for a failed job, and `leaderboard.json` (`make jobs-leaderboard` writes to the local stack only).
