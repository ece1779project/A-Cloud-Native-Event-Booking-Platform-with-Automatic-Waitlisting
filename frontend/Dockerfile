FROM node:24-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./frontend/
RUN cd frontend && npm ci
COPY doc/openapi.yaml ./doc/openapi.yaml
COPY frontend/ ./frontend/
RUN cd frontend && npm run build

FROM nginx:1.29-alpine
# The image's entrypoint renders the template and reads the local DNS resolvers.
ENV API_UPSTREAM=api:8000 \
    WEBSOCKET_UPSTREAM=websocket:8000 \
    NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 \
    NGINX_ENVSUBST_FILTER="^(API_UPSTREAM|WEBSOCKET_UPSTREAM|NGINX_LOCAL_RESOLVERS)$"
COPY frontend/nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/frontend/dist /usr/share/nginx/html
EXPOSE 8080
