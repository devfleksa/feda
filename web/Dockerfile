# Static demo site: landing page (index.html) and admin console (admin.html).
# Build from this folder (Coolify: Base Directory /web, Dockerfile build pack, Ports Exposes 3000):
#   docker build -t feda-web web/
FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html admin.html admin.css admin.js favicon.svg share.jpg /usr/share/nginx/html/
COPY assets /usr/share/nginx/html/assets
COPY data /usr/share/nginx/html/data
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1:3000/health || exit 1
