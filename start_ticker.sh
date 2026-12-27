#!/bin/bash
SHORTNAME="ticker.py"
GREPNAME="python.*$SHORTNAME"
if  pgrep -A -f "$GREPNAME" >/dev/null; then
	echo "Already running $SHORTNAME!";
	exit 1;
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
echo "Starting $SHORTNAME in $SCRIPT_DIR";
DATE=`date +"%Y%m%d_%H%M%S"`
nohup /usr/bin/python3 $SCRIPT_DIR/ticker.py $@ >> $SCRIPT_DIR/ticker.$DATE.log 2>&1 < /dev/null &
exit 0
