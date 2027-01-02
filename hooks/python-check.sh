#!/usr/bin/env bash
# At a chat start: warns when `python --version` fails or takes over 10 s. The
# hooks and guards run as `python`, so without it they do not work, and a hook
# written in Python could not say so. It starts like bell.sh, and besides
# `python` it uses only bash builtins.
read -r -N 200000000 input || :
# `exec`, so that $! is python itself: its exit code, and what to stop.
read -r -d '' -t 10 said < <(exec python --version 2>&1 </dev/null)
if (($? > 128)); then
  kill $! 2>/dev/null
  problem="did not answer within 10 s"
else
  wait $!
  code=$?
  if ((code == 0)) && [[ $said == "Python "* ]]; then
    printf '{}\n'
    exit 0
  fi
  problem="failed (exit code $code)"
fi
where=$(command -v python) || where="not on PATH"
where=${where//\\/\\\\}
where=${where//\"/\\\"}
case $OSTYPE in
  msys* | cygwin*) fix="run setup.ps1 in RS.AI (a python under WindowsApps: turn off its app execution alias first)" ;;
  *) fix="install Python 3 so that \`python\` runs (on Debian and Ubuntu: the package python-is-python3)" ;;
esac
printf '{"systemMessage":"RS.AI: `python --version` %s, so the hooks and guards do not work. python: %s. Fix: %s, then start a new chat."}\n' "$problem" "$where" "$fix"
exit 0
