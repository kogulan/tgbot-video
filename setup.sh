#!/usr/bin/env bash
set -euo pipefail

BOT_DIR="/home/ubuntu/videobot"
ENV_FILE="$BOT_DIR/bot.env"
OLD_ENV_FILE="$BOT_DIR/.env"
DOWNLOAD_DIR="$BOT_DIR/downloads"

GREEN="\033[0;32m"
YELLOW="\033[1;33m"
RED="\033[0;31m"
CYAN="\033[0;36m"
NC="\033[0m"

ok() { echo -e "${GREEN}[OK]${NC} $*" >&2; }
warn() { echo -e "${YELLOW}[WARN]${NC} $*" >&2; }
err() { echo -e "${RED}[ERROR]${NC} $*" >&2; }
info() { echo -e "${CYAN}[INFO]${NC} $*" >&2; }

need_root() {
  if [[ "${EUID}" -ne 0 ]]; then
    err "Run this script with sudo: sudo bash setup.sh"
    exit 1
  fi
}

require_ubuntu_user() {
  if ! id ubuntu >/dev/null 2>&1; then
    err "This installer expects an 'ubuntu' user. Create it or update BOT_DIR/User in setup.sh."
    exit 1
  fi
}

require_sources() {
  if [[ ! -f "./bot.py" || ! -f "./dashboard.py" ]]; then
    err "bot.py and dashboard.py must be in the same directory as setup.sh"
    exit 1
  fi
}

prompt_secret() {
  local label="$1"
  local value=""
  while [[ -z "$value" ]]; do
    read -r -s -p "$label: " value
    echo
    [[ -z "$value" ]] && warn "Value cannot be empty."
  done
  printf "%s" "$value"
}

prompt_value() {
  local label="$1"
  local value=""
  while [[ -z "$value" ]]; do
    read -r -p "$label: " value
    [[ -z "$value" ]] && warn "Value cannot be empty."
  done
  printf "%s" "$value"
}

env_get() {
  local key="$1"
  local line=""
  local env_path="$ENV_FILE"
  if [[ ! -f "$env_path" && -f "$OLD_ENV_FILE" ]]; then
    env_path="$OLD_ENV_FILE"
  fi
  if [[ ! -f "$env_path" ]]; then
    return 1
  fi
  line="$(grep -m1 "^${key}=" "$env_path" 2>/dev/null || true)"
  if [[ -z "$line" ]]; then
    return 1
  fi
  local value="${line#*=}"
  value="${value%\"}"
  value="${value#\"}"
  value="${value%\'}"
  value="${value#\'}"
  printf "%s" "$value"
}

mask_value() {
  local value="$1"
  if [[ "${#value}" -le 8 ]]; then
    printf "********"
  else
    printf "%s...%s" "${value:0:4}" "${value: -4}"
  fi
}

confirm_keep_existing() {
  local label="$1"
  local value="$2"
  local secret="${3:-false}"
  local display="$value"
  local answer=""
  if [[ "$secret" == "true" ]]; then
    display="$(mask_value "$value")"
  fi
  read -r -p "$label is already set ($display). Keep it? [Y/n]: " answer
  [[ -z "$answer" || "$answer" =~ ^[Yy]$ ]]
}

prompt_config_value() {
  local __result_var="$1"
  local env_key="$2"
  local label="$3"
  local validator="${4:-}"
  local secret="${5:-false}"
  local default_value="${6:-}"
  local existing=""
  local value=""

  if existing="$(env_get "$env_key")" && [[ -n "$existing" ]]; then
    if confirm_keep_existing "$label" "$existing" "$secret"; then
      printf -v "$__result_var" "%s" "$existing"
      return
    fi
  fi

  while true; do
    if [[ "$secret" == "true" ]]; then
      value="$(prompt_secret "$label")"
    elif [[ -n "$default_value" ]]; then
      read -r -p "$label [$default_value]: " value
      value="${value:-$default_value}"
    else
      value="$(prompt_value "$label")"
    fi

    if [[ -z "$validator" ]] || "$validator" "$value"; then
      printf -v "$__result_var" "%s" "$value"
      return
    fi
    warn "Invalid value for $label."
  done
}

prompt_existing_admin_id() {
  local first_admin=""
  if [[ -f "$BOT_DIR/admins.txt" ]]; then
    first_admin="$(grep -m1 -E '^[0-9]+$' "$BOT_DIR/admins.txt" || true)"
  fi
  if [[ -n "$first_admin" ]]; then
    if confirm_keep_existing "Telegram Admin user ID" "$first_admin" "false"; then
      ADMIN_ID="$first_admin"
      return
    fi
  fi
  while true; do
    ADMIN_ID="$(prompt_value "Telegram Admin user ID")"
    validate_number "$ADMIN_ID" && break
    warn "Telegram user ID must be numeric."
  done
}

validate_domain() {
  [[ "$1" == *.* && "$1" != *"@"* && "$1" =~ ^[A-Za-z0-9.-]+$ ]]
}

validate_number() {
  [[ "$1" =~ ^[0-9]+$ ]]
}

validate_email() {
  [[ "$1" == *"@"* ]]
}

collect_inputs() {
  prompt_config_value BOT_TOKEN BOT_TOKEN "Telegram Bot Token" "" true
  prompt_config_value DOMAIN DOMAIN "NoIP domain name, e.g. myvideo.ddns.net" validate_domain false
  prompt_existing_admin_id
  EXISTING_DASHBOARD_PASS="$(env_get DASHBOARD_PASS || true)"
  prompt_config_value DASHBOARD_PASS DASHBOARD_PASS "Dashboard password" "" true
  if [[ -z "$EXISTING_DASHBOARD_PASS" || "$DASHBOARD_PASS" != "$EXISTING_DASHBOARD_PASS" ]]; then
    while true; do
      DASHBOARD_PASS2="$(prompt_secret "Confirm dashboard password")"
      [[ "$DASHBOARD_PASS" == "$DASHBOARD_PASS2" ]] && break
      warn "Passwords do not match."
    done
  fi
  prompt_config_value MAX_CONCURRENT_DOWNLOADS MAX_CONCURRENT_DOWNLOADS "Max concurrent downloads" validate_number false 2
  prompt_config_value RATE_LIMIT_COUNT RATE_LIMIT_COUNT "Rate limit per hour" validate_number false 5
  prompt_config_value LETSENCRYPT_EMAIL LETSENCRYPT_EMAIL "Email for Let's Encrypt" validate_email false
  EXISTING_WEBHOOK_SECRET="$(env_get WEBHOOK_SECRET || true)"
  if [[ -n "$EXISTING_WEBHOOK_SECRET" ]] && confirm_keep_existing "Webhook secret" "$EXISTING_WEBHOOK_SECRET" true; then
    WEBHOOK_SECRET="$EXISTING_WEBHOOK_SECRET"
  else
    WEBHOOK_SECRET="$(openssl rand -hex 32)"
    ok "Generated new webhook secret."
  fi
}

install_packages() {
  info "Installing packages..."
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y \
    python3 python3-pip python3-venv ffmpeg nginx certbot python3-certbot-nginx \
    curl wget git unzip openssl ufw build-essential cron dnsutils nodejs
  if command -v node >/dev/null 2>&1; then
    ok "Node runtime available: $(node -v)"
  else
    warn "node command was not found after installing nodejs. YouTube JS challenge solving may fail."
  fi
  ok "Packages installed."
}

install_oci_firewall_fallback() {
  info "Installing OCI firewall persistence service..."
  cat > /usr/local/sbin/videobot-oci-firewall.sh <<'EOF'
#!/usr/bin/env bash
set -e
iptables -D INPUT -j REJECT --reject-with icmp-host-prohibited 2>/dev/null || true
iptables -D FORWARD -j REJECT --reject-with icmp-host-prohibited 2>/dev/null || true
iptables -C INPUT -p tcp --dport 22 -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport 22 -j ACCEPT
iptables -C INPUT -p tcp --dport 80 -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport 80 -j ACCEPT
iptables -C INPUT -p tcp --dport 443 -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport 443 -j ACCEPT
EOF
  chmod +x /usr/local/sbin/videobot-oci-firewall.sh

  cat > /etc/systemd/system/videobot-oci-firewall.service <<'EOF'
[Unit]
Description=Apply VideoBot OCI firewall compatibility rules
After=network-pre.target
Wants=network-pre.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/videobot-oci-firewall.sh
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now videobot-oci-firewall.service
  ok "OCI firewall persistence service installed."
}


configure_firewall() {
  info "Configuring UFW and OCI iptables rules..."
  ufw allow 22/tcp
  ufw allow 80/tcp
  ufw allow 443/tcp
  ufw --force enable

  iptables -D INPUT -j REJECT --reject-with icmp-host-prohibited 2>/dev/null || true
  iptables -D FORWARD -j REJECT --reject-with icmp-host-prohibited 2>/dev/null || true
  iptables -C INPUT -p tcp --dport 22 -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport 22 -j ACCEPT
  iptables -C INPUT -p tcp --dport 80 -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport 80 -j ACCEPT
  iptables -C INPUT -p tcp --dport 443 -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport 443 -j ACCEPT
  install_oci_firewall_fallback
  ok "Firewall configured."
}

install_app() {
  info "Installing VideoBot files..."
  mkdir -p "$DOWNLOAD_DIR"
  if [[ "$(readlink -f ./bot.py)" != "$(readlink -f "$BOT_DIR/bot.py" 2>/dev/null || true)" ]]; then
    cp ./bot.py "$BOT_DIR/bot.py"
  fi
  if [[ "$(readlink -f ./dashboard.py)" != "$(readlink -f "$BOT_DIR/dashboard.py" 2>/dev/null || true)" ]]; then
    cp ./dashboard.py "$BOT_DIR/dashboard.py"
  fi
  touch "$BOT_DIR/bot.log"
  touch "$BOT_DIR/cookies.txt"
  chown -R ubuntu:ubuntu "$BOT_DIR"

  sudo -u ubuntu python3 -m venv "$BOT_DIR/venv"
  sudo -u ubuntu "$BOT_DIR/venv/bin/pip" install --upgrade pip wheel
  sudo -u ubuntu "$BOT_DIR/venv/bin/pip" install "python-telegram-bot[webhooks]==21.5" "yt-dlp[default]" requests

  write_env_file
  ensure_id_in_file "$BOT_DIR/allowed_users.txt" "$ADMIN_ID"
  ensure_id_in_file "$BOT_DIR/admins.txt" "$ADMIN_ID"
  for file in history.json stats.json daily_stats.json rate_limit.json rate_overrides.json favourites.json user_lang.json in_progress.json; do
    [[ -f "$BOT_DIR/$file" ]] || echo "{}" > "$BOT_DIR/$file"
  done
  [[ -f "$BOT_DIR/banned.json" ]] || echo "[]" > "$BOT_DIR/banned.json"
  chown -R ubuntu:ubuntu "$BOT_DIR"
  ok "Application files installed."
}

env_line() {
  local key="$1"
  local value="$2"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  printf '%s="%s"\n' "$key" "$value"
}

write_env_file() {
  local tmp_env="$ENV_FILE.tmp"
  {
    env_line BOT_TOKEN "$BOT_TOKEN"
    env_line DOMAIN "$DOMAIN"
    env_line LETSENCRYPT_EMAIL "$LETSENCRYPT_EMAIL"
    env_line WEBHOOK_PORT "8443"
    env_line WEBHOOK_SECRET "$WEBHOOK_SECRET"
    env_line COOKIES_FILE "$BOT_DIR/cookies.txt"
    env_line DOWNLOAD_DIR "$DOWNLOAD_DIR"
    env_line ALLOWED_USERS_FILE "$BOT_DIR/allowed_users.txt"
    env_line ADMIN_FILE "$BOT_DIR/admins.txt"
    env_line HISTORY_FILE "$BOT_DIR/history.json"
    env_line RATE_FILE "$BOT_DIR/rate_limit.json"
    env_line STATS_FILE "$BOT_DIR/stats.json"
    env_line OVERRIDES_FILE "$BOT_DIR/rate_overrides.json"
    env_line LANG_FILE "$BOT_DIR/user_lang.json"
    env_line DAILY_STATS_FILE "$BOT_DIR/daily_stats.json"
    env_line FAVS_FILE "$BOT_DIR/favourites.json"
    env_line BAN_FILE "$BOT_DIR/banned.json"
    env_line COOKIE_REMIND_FILE "$BOT_DIR/cookie_remind.txt"
    env_line IN_PROGRESS_FILE "$BOT_DIR/in_progress.json"
    env_line FILE_EXPIRE_SECONDS "3600"
    env_line MAX_CONCURRENT_DOWNLOADS "$MAX_CONCURRENT_DOWNLOADS"
    env_line DISK_WARN_GB "10"
    env_line RATE_LIMIT_COUNT "$RATE_LIMIT_COUNT"
    env_line RATE_LIMIT_WINDOW_HOURS "1"
    env_line COOKIE_REMIND_DAYS "30"
    env_line DASHBOARD_PORT "8081"
    env_line DASHBOARD_PASS "$DASHBOARD_PASS"
  } > "$tmp_env"
  mv "$tmp_env" "$ENV_FILE"
  if [[ -f "$OLD_ENV_FILE" ]]; then
    cp "$OLD_ENV_FILE" "$OLD_ENV_FILE.bak"
    rm -f "$OLD_ENV_FILE"
    ok "Migrated .env to bot.env and saved old copy as .env.bak."
  fi
}

ensure_id_in_file() {
  local path="$1"
  local id="$2"
  touch "$path"
  if ! grep -qxF "$id" "$path"; then
    echo "$id" >> "$path"
  fi
}

write_nginx_http() {
  mkdir -p /var/www/html/.well-known/acme-challenge
  chown -R www-data:www-data /var/www/html
  cat > /etc/nginx/sites-available/videobot <<EOF
server {
    listen 80;
    server_name $DOMAIN;

    location /.well-known/acme-challenge/ {
        root /var/www/html;
    }

    location /health {
        proxy_pass http://127.0.0.1:8081/health;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
    }

    location / {
        proxy_pass http://127.0.0.1:8443;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Telegram-Bot-Api-Secret-Token \$http_x_telegram_bot_api_secret_token;
    }
}
EOF
  ln -sf /etc/nginx/sites-available/videobot /etc/nginx/sites-enabled/videobot
  rm -f /etc/nginx/sites-enabled/default
  nginx -t
  systemctl restart nginx
}

write_nginx_https() {
  cat > /etc/nginx/sites-available/videobot <<EOF
server {
    listen 80;
    server_name $DOMAIN;
    location /.well-known/acme-challenge/ { root /var/www/html; }
    location / { return 301 https://\$host\$request_uri; }
}

server {
    listen 443 ssl http2;
    server_name $DOMAIN;

    ssl_certificate /etc/letsencrypt/live/$DOMAIN/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$DOMAIN/privkey.pem;

    client_max_body_size 2000M;

    location /videos/ {
        alias $DOWNLOAD_DIR/;
        add_header Content-Disposition "attachment";
        try_files \$uri =404;
    }

    location /health {
        proxy_pass http://127.0.0.1:8081/health;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
    }

    location /dashboard {
        proxy_pass http://127.0.0.1:8081/dashboard;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
    }

    location /login {
        proxy_pass http://127.0.0.1:8081/login;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
    }

    location /api/logs {
        proxy_pass http://127.0.0.1:8081/api/logs;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
    }

    location / {
        proxy_pass http://127.0.0.1:8443;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Telegram-Bot-Api-Secret-Token \$http_x_telegram_bot_api_secret_token;
    }
}
EOF
  nginx -t
  systemctl restart nginx
}

run_certbot() {
  info "Requesting Let's Encrypt certificate..."
  set +e
  certbot certonly --webroot -w /var/www/html -d "$DOMAIN" --email "$LETSENCRYPT_EMAIL" --agree-tos --non-interactive --deploy-hook "systemctl reload nginx"
  CERTBOT_STATUS=$?
  set -e
  if [[ "$CERTBOT_STATUS" -eq 0 ]]; then
    write_nginx_https
    ok "HTTPS configured."
  else
    warn "Certbot failed. DNS may not have propagated yet, or public HTTP/80 is still blocked."
    warn "If retries keep timing out, also check your OCI subnet security list/NSG allows TCP 80 and 443 from 0.0.0.0/0."
    warn "Retry later with:"
    echo "sudo certbot certonly --webroot -w /var/www/html -d $DOMAIN --email $LETSENCRYPT_EMAIL --agree-tos"
    warn "After success, rerun setup.sh or copy the HTTPS nginx block from this script."
  fi
}

write_services() {
  info "Writing systemd services..."
  cat > /etc/systemd/system/videobot.service <<EOF
[Unit]
Description=VideoBot Telegram webhook service
After=network-online.target
Wants=network-online.target

[Service]
User=ubuntu
WorkingDirectory=$BOT_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$BOT_DIR/venv/bin/python3 $BOT_DIR/bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

  cat > /etc/systemd/system/videobot-dashboard.service <<EOF
[Unit]
Description=VideoBot dashboard service
After=network-online.target
Wants=network-online.target

[Service]
User=ubuntu
WorkingDirectory=$BOT_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$BOT_DIR/venv/bin/python3 $BOT_DIR/dashboard.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

  systemctl daemon-reload
  systemctl enable videobot.service videobot-dashboard.service
  systemctl restart videobot-dashboard.service
  systemctl restart videobot.service
}

install_cron_jobs() {
  info "Installing cron jobs..."
  systemctl enable --now cron
  
  # Remove legacy cron jobs from ubuntu user's crontab
  local ubuntu_cron=""
  if ubuntu_cron="$(crontab -u ubuntu -l 2>/dev/null)"; then
    local new_ubuntu_cron
    new_ubuntu_cron="$(echo "$ubuntu_cron" | grep -vE "(yt-dlp|certbot renew)" || true)"
    if [[ -n "$new_ubuntu_cron" ]]; then
      echo "$new_ubuntu_cron" | crontab -u ubuntu -
    else
      crontab -u ubuntu -r 2>/dev/null || true
    fi
  fi

  # Install yt-dlp auto-update cron job in root's crontab (so it can restart the service)
  CRON_TMP="$(mktemp)"
  crontab -l 2>/dev/null > "$CRON_TMP" || true
  sed -i '/yt-dlp/d' "$CRON_TMP"
  echo "0 3 * * 0 $BOT_DIR/venv/bin/pip install -U \"yt-dlp[default]\" && systemctl restart videobot >/dev/null 2>&1" >> "$CRON_TMP"
  crontab "$CRON_TMP"
  rm -f "$CRON_TMP"
  ok "Cron jobs installed."
}

verify() {
  info "Verifying services..."
  if systemctl is-active --quiet videobot-dashboard.service; then ok "Dashboard service active"; else warn "Dashboard service is not active. Check: sudo journalctl -u videobot-dashboard -n 80"; fi
  if systemctl is-active --quiet videobot.service; then ok "Bot service active"; else warn "Bot service is not active. Check: sudo journalctl -u videobot -n 80"; fi
  if curl -fsS "http://127.0.0.1:8081/health" >/dev/null; then ok "Local /health works"; else warn "Local /health failed"; fi
}

summary() {
  PUBLIC_IP="$(curl -s ifconfig.me || true)"
  echo
  ok "VideoBot setup complete."
  echo "Domain: https://$DOMAIN"
  echo "Dashboard: https://$DOMAIN/dashboard"
  echo "Health: https://$DOMAIN/health"
  echo "Server IP: ${PUBLIC_IP:-unknown}"
  echo
  info "Manual steps remaining:"
  echo "1. Upload cookies.txt for YouTube/Instagram/Facebook:"
  echo "   scp cookies.txt ubuntu@${PUBLIC_IP:-SERVER_IP}:$BOT_DIR/cookies.txt"
  echo "2. Set up UptimeRobot monitor: https://$DOMAIN/health every 5 minutes."
  echo "3. Confirm your NoIP free domain every 30 days."
  echo "4. Open Telegram, find your bot, and send /start."
  echo
  warn "OCI free tier has a static IP. NoIP DUC is not needed if the domain is pointed manually."
}

main() {
  need_root
  require_ubuntu_user
  require_sources
  collect_inputs
  install_packages
  configure_firewall
  install_app
  write_nginx_http
  run_certbot
  write_services
  install_cron_jobs
  verify
  summary
}

main "$@"
