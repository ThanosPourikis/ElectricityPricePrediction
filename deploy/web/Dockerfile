# The static web server of the site (DEC-045). Built from the repo root:
# docker compose -f deploy/docker-compose.yml build web
FROM node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build
WORKDIR /repo/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
# The page imports the JSON Schemas of the files it reads.
COPY schemas /repo/schemas
COPY frontend ./
# nginx serves the .gz file next to a file to every client that accepts gzip.
RUN npm run build \
    && find dist -type f \( -name '*.html' -o -name '*.js' -o -name '*.css' -o -name '*.svg' -o -name '*.txt' \) \
        -exec gzip -9 -k {} +

FROM nginx:1.31.11-alpine-slim@sha256:16e1ee2677b0d3bd86f318c5d92e53e77fd84ee60a51313f712b805367059865
# The pinned image lags behind the Alpine security fixes, so take them at build time.
# /srv/data takes the export volume: an empty volume copies this owner, the user of the exporter.
RUN apk upgrade --no-cache \
    && rm -r /usr/share/nginx/html \
    && install -d -o 10001 -g 10001 -m 755 /srv/data
COPY deploy/web/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /repo/frontend/dist /usr/share/nginx/html
USER 101:101
# Run nginx itself: the entrypoint scripts of the image write configuration, which is fixed here.
ENTRYPOINT ["nginx", "-g", "daemon off;"]
CMD []
