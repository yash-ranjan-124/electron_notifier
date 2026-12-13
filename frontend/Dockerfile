# Development server. A production static build arrives in Phase 7.
FROM node:24-alpine
WORKDIR /srv
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
