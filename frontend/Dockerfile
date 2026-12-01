FROM node:24-alpine AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm test && npm run build

# The build is plain files, so a small web server (running as non-root) is enough.
FROM nginxinc/nginx-unprivileged:alpine
COPY --from=build /app/out /usr/share/nginx/html
