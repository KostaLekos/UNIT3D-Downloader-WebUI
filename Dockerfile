FROM node:20-alpine

# Install bash and Java 21
RUN apk add --no-cache bash python3 py3-requests

WORKDIR /app

COPY html /app/html
COPY backend /app/backend

EXPOSE 30402

CMD ["node", "backend/node.js"]

