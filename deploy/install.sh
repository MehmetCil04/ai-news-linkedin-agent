#!/usr/bin/env bash
# systemd kullanıcı zamanlayıcılarını kurar.
#   ./deploy/install.sh          → kuru mod (agent run --dry): Aşama 7, Sheets/Telegram'a yazmaz
#   ./deploy/install.sh --live   → canlı mod (agent run): taslaklar Sheets'e, bildirim Telegram'a
#   ./deploy/install.sh --remove → zamanlayıcıları kaldırır
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
UNITS=(linkedin-agent.service linkedin-agent.timer linkedin-daily.service linkedin-daily.timer linkedin-bot.service)

if [[ "${1:-}" == "--remove" ]]; then
    systemctl --user disable --now linkedin-agent.timer linkedin-daily.timer linkedin-bot.service 2>/dev/null || true
    for u in "${UNITS[@]}"; do rm -f "$UNIT_DIR/$u"; done
    systemctl --user daemon-reload
    echo "Zamanlayıcılar kaldırıldı."
    exit 0
fi

RUN_ARGS="--dry"
[[ "${1:-}" == "--live" ]] && RUN_ARGS=""

if [[ ! -x "$PROJECT/.venv/bin/agent" ]]; then
    echo "Önce 'uv sync' çalıştır (.venv/bin/agent yok)." >&2
    exit 1
fi

mkdir -p "$UNIT_DIR"
for u in "${UNITS[@]}"; do
    sed -e "s|@PROJECT@|$PROJECT|g" -e "s|@RUN_ARGS@|$RUN_ARGS|g" "$PROJECT/deploy/$u" > "$UNIT_DIR/$u"
done
systemctl --user daemon-reload
systemctl --user enable --now linkedin-agent.timer linkedin-daily.timer
# Telegram onay botu yalnızca canlı modda (kuru modda tabloya taslak gitmez)
if [[ -z "$RUN_ARGS" ]]; then
    systemctl --user enable linkedin-bot.service
    systemctl --user restart linkedin-bot.service
fi

echo "Kuruldu (${RUN_ARGS:-canlı mod}). Zamanlayıcılar:"
systemctl --user list-timers 'linkedin-*' --no-pager
[[ -z "$RUN_ARGS" ]] && systemctl --user --no-pager status linkedin-bot.service | head -3
if ! loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q "yes"; then
    echo
    echo "Not: Zamanlayıcılar yalnızca oturum açıkken çalışır. Oturum açmadan da çalışsın istersen:"
    echo "  loginctl enable-linger $USER"
fi
