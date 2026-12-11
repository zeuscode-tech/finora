FROM node:22.16.0-alpine
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ARG API_INTERNAL_ORIGIN=http://api:8000
ENV API_INTERNAL_ORIGIN=${API_INTERNAL_ORIGIN}
RUN npm run build
RUN addgroup -S app && adduser -S app -G app
USER app
EXPOSE 3000
CMD ["npm", "run", "start"]
