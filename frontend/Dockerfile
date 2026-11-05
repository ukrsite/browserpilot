# syntax=docker/dockerfile:1
# BrowserPilot operator console (S8). Multi-stage build producing the Next.js standalone
# server; NEXT_PUBLIC_API_ORIGIN is baked at build time for the middleware Origin rewrite,
# while API_INTERNAL_ORIGIN (the private api hop) is read at runtime (contract C10/C12).
FROM node:22-alpine AS deps
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:22-alpine AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_API_ORIGIN=http://localhost:3000
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0 NEXT_TELEMETRY_DISABLED=1
RUN addgroup -S bp -g 10001 && adduser -S bp -G bp -u 10001
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
USER bp
EXPOSE 3000
CMD ["node", "server.js"]
