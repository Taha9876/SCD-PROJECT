# syntax=docker/dockerfile:1.7
# M1 web UI: React build served by unprivileged nginx, /api proxied to the gateway.
FROM node:22.12-alpine AS build
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY tsconfig.json vite.config.ts vitest.config.ts index.html .eslintrc.cjs ./
COPY public ./public
COPY src ./src
RUN npm run build

FROM nginx:1.30-alpine AS runtime
RUN apk upgrade --no-cache && addgroup -g 10001 -S app && adduser -u 10001 -S app -G app
COPY --from=build /build/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY docker-entrypoint.sh /docker-entrypoint-ideagate.sh
RUN chmod +x /docker-entrypoint-ideagate.sh \
 && sed -i 's|^pid .*|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
 && sed -i '/^user /d' /etc/nginx/nginx.conf \
 && chown -R app:app /usr/share/nginx/html /var/cache/nginx /etc/nginx/conf.d
USER 10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s CMD wget -q --spider http://127.0.0.1:8080/healthz || exit 1
ENTRYPOINT ["/docker-entrypoint-ideagate.sh"]
CMD ["nginx", "-g", "daemon off;"]
