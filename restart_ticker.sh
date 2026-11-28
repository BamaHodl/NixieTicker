SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
$SCRIPT_DIR/stop_ticker.sh
$SCRIPT_DIR/start_ticker.sh $@
