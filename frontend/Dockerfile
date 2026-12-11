FROM node:22.22.3-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.30.8-alpine@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3
# Correctifs de sécurité Alpine publiés depuis la construction de l’image de base (contrôle Trivy de la CI).
RUN apk upgrade --no-cache
COPY --from=build /app/dist/ /usr/share/nginx/html/
