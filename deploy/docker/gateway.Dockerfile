# Pi gateway image. Build context: repository root.
FROM node:22.23.5-alpine3.24@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS build
WORKDIR /app
COPY reasoning-worker/package.json reasoning-worker/package-lock.json ./
RUN npm ci --ignore-scripts
COPY reasoning-worker/tsconfig.json reasoning-worker/tsconfig.build.json ./
COPY reasoning-worker/src ./src
RUN npm run build && npm prune --omit=dev --ignore-scripts

FROM node:22.23.5-alpine3.24@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a
ENV NODE_ENV=production
# Alpine has fixed busybox and openssl (CVE-2026-140044, CVE-2026-107494, CVE-2026-124709) that the pinned base lacks.
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client libcrypto3 libssl3
# The gateway runs `node dist/main.js` only. npm, npx, corepack and yarn (and the vulnerable packages npm bundles:
# tar, minimatch, brace-expansion, glob, cross-spawn, picomatch, pacote, sigstore, ip-address) are build tooling and
# are removed from the runtime image instead of being suppressed in the scan.
RUN rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
      /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack /opt/yarn-* /usr/local/bin/yarn /usr/local/bin/yarnpkg
WORKDIR /app
COPY --from=build --chown=node:node /app/package.json ./
COPY --from=build --chown=node:node /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/dist ./dist
USER node
EXPOSE 8081
CMD ["node", "dist/main.js"]
