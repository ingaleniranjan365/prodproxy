# The website (a copy of website/), served by unprivileged nginx, with Match me and Ask me switched on and pointed at
# /api, which this same nginx proxies to the gateway. Same origin: no CORS, and one public entry point.
FROM nginxinc/nginx-unprivileged:1.27.5-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY site/ /usr/share/nginx/html/
EXPOSE 8080
