# Pi gateway image. Build context: repository root.
FROM node:22.19.0-alpine3.22 AS build
WORKDIR /app
COPY reasoning-worker/package.json reasoning-worker/package-lock.json ./
RUN npm ci --ignore-scripts
COPY reasoning-worker/tsconfig.json reasoning-worker/tsconfig.build.json ./
COPY reasoning-worker/src ./src
RUN npm run build && npm prune --omit=dev --ignore-scripts

FROM node:22.19.0-alpine3.22
ENV NODE_ENV=production
WORKDIR /app
COPY --from=build --chown=node:node /app/package.json ./
COPY --from=build --chown=node:node /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/dist ./dist
USER node
EXPOSE 8081
CMD ["node", "dist/main.js"]
