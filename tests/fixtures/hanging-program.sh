#!/bin/sh
# Param: $STARTED folder that gets a file named like the program once it runs
touch "$STARTED/${0##*/}"
exec sleep 30
