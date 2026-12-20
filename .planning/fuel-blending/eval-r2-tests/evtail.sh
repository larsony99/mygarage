#!/bin/sh
# Shows the result tail of an evrun log without the app's log chatter.
grep -v '^20[0-9][0-9]-[0-9][0-9]-[0-9][0-9] ' "$1" | tail -${2:-60}
