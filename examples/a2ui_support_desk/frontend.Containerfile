FROM node:24-alpine AS build

WORKDIR /app
COPY examples/a2ui_support_desk/frontend/package*.json ./
RUN npm ci
COPY examples/a2ui_support_desk/frontend/ ./
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30-alpine
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1
COPY examples/a2ui_support_desk/nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
