FROM nginxinc/nginx-unprivileged:1.27-alpine

COPY --chown=nginx:nginx nginx.conf /etc/nginx/conf.d/default.conf
COPY --chown=nginx:nginx index.html download.html privacy.html case-study.html site.css /usr/share/nginx/html/
COPY --chown=nginx:nginx back-to-top.js /usr/share/nginx/html/back-to-top.js
COPY --chown=nginx:nginx hyperagent-os.html hyperagent-os.css hyperagent-os.js /usr/share/nginx/html/
COPY --chown=nginx:nginx assets/ /usr/share/nginx/html/assets/
COPY --chown=nginx:nginx desktop/ /usr/share/nginx/html/desktop/

EXPOSE 8080
