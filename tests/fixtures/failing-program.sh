#!/bin/sh
# Param: $FAILS_AT word in the arguments that lets the call fail
case "$*" in
*"$FAILS_AT"*) exit 2 ;;
esac
PATH="${PATH#*:}"
exec "${0##*/}" "$@"
