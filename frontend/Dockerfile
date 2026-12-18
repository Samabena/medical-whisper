# Frontend React — build Vite multi-stage puis service statique nginx.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
# npm ci : exactement les versions du lock (build reproductible).
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.28-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
