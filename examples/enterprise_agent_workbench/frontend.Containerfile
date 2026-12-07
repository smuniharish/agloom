FROM node:24-alpine AS build

WORKDIR /app
COPY examples/enterprise_agent_workbench/frontend/package*.json ./
RUN npm ci
COPY examples/enterprise_agent_workbench/frontend/ ./
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30-alpine
COPY examples/enterprise_agent_workbench/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080