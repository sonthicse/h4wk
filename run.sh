#!/usr/bin/env bash
# Chạy API và web. Dùng: ./run.sh [start|stop|restart|status|logs|fg] [--prod]
# --prod: build giao diện rồi phục vụ bản đã nén (nhẹ hơn dev ~60 lần)
set -u
cd "$(dirname "$0")"
mkdir -p data
PID_FILE=data/run.pid
LOG_FILE=data/run.log

running() { [ -f "$PID_FILE" ] && kill -0 -- "-$(cat "$PID_FILE")" 2>/dev/null; }

stop() {
  if ! running; then
    echo "Not running"
    rm -f "$PID_FILE"
    return 0
  fi
  local pgid
  pgid=$(cat "$PID_FILE")
  kill -TERM -- "-$pgid" 2>/dev/null
  for _ in $(seq 40); do
    kill -0 -- "-$pgid" 2>/dev/null || break
    sleep 0.5
  done
  # uvicorn --reload có thể treo sau SIGTERM, ép tắt để giải phóng cổng
  kill -KILL -- "-$pgid" 2>/dev/null
  rm -f "$PID_FILE"
  echo "Stopped"
}

start() {
  if running; then
    echo "Already running (PGID $(cat "$PID_FILE")), logs: ./run.sh logs"
    return 1
  fi
  # setsid tạo nhóm tiến trình riêng để stop tắt được cả cây
  setsid "$0" fg "$@" >"$LOG_FILE" 2>&1 </dev/null &
  echo $! >"$PID_FILE"
  echo "Started (PGID $!), logs: ./run.sh logs, stop: ./run.sh stop"
}

case "${1:-start}" in
  fg)
    trap 'trap - INT TERM HUP EXIT; kill 0' INT TERM HUP EXIT
    (cd backend && exec uv run uvicorn h4wk.api.app:app --reload) 2>&1 | sed -u 's/^/[api] /' &
    if [ "${2:-}" = --prod ]; then
      (cd web && npm run build && exec npx vite preview --port 3000 --strictPort) 2>&1 | sed -u 's/^/[web] /' &
    else
      (cd web && exec npm run dev) 2>&1 | sed -u 's/^/[web] /' &
    fi
    wait
    ;;
  start) start "${2:-}" ;;
  stop) stop ;;
  restart) stop; start "${2:-}" ;;
  status) if running; then echo "Running (PGID $(cat "$PID_FILE"))"; else echo "Not running"; fi ;;
  logs) tail -n 50 -f "$LOG_FILE" ;;
  *) echo "Usage: $0 [start|stop|restart|status|logs|fg] [--prod]"; exit 1 ;;
esac
