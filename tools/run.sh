#!/usr/bin/env bash
# One run of the bot on GitHub Actions.
# A run is a series of rounds: the bot does a round, its records are saved on the `state` branch,
# and if it asked for another round (it writes "<seconds> [retry]" into $BOT_NEXT_FILE) we wait and go again.
# The bot decides whether there is more to do; the limits below only make sure a run always ends.
set -u

mode="${MODE:-tick}"
max_rounds="${BOT_MAX_ROUNDS:-80}"
hard_stop_min="${BOT_HARD_STOP_MIN:-195}"
next="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/shufflebot-next"
export BOT_NEXT_FILE="$next"
export BOT_RUN_STARTED="${BOT_RUN_STARTED:-$(date +%s)}"
hard_stop=$(( $(date +%s) + hard_stop_min * 60 ))

save() {
  [ -e .state/.git ] || return 0
  git -C .state add -A || return 1
  if ! git -C .state diff --cached --quiet; then
    git -C .state -c user.name="shufflebot" -c user.email="shufflebot@users.noreply.github.com" \
      commit -q -m "kayıt $(date -u +%Y-%m-%dT%H:%MZ)" || return 1
    git -C .state push -q origin HEAD:state || return 1
  fi
}

rc=0
round=0
retries=0
while :; do
  round=$((round + 1))
  rm -f "$next"
  BOT_ROUND="$round" ${BOT_PY:-python3 -m bot.main} "$mode" || rc=$?
  [ "$mode" = tick ] || break
  save || echo "kayıtlar şimdi saklanamadı, bir sonraki turda yeniden denenecek"
  [ "$rc" -eq 0 ] || break
  [ -s "$next" ] || break
  line=""
  IFS= read -r line < "$next" || true
  [[ "$line" =~ ^([0-9]{1,4})(\ retry)?$ ]] || break      # anything else is not an answer we understand
  wait_s="${BASH_REMATCH[1]}"
  kind="${BASH_REMATCH[2]# }"
  wait_s=$((10#$wait_s))
  [ "$wait_s" -ge 1 ] && [ "$wait_s" -le 1800 ] || break
  if [ "$kind" = retry ]; then
    retries=$((retries + 1))
    [ "$retries" -le 3 ] || break
  else
    retries=0
  fi
  [ "$round" -lt "$max_rounds" ] || break
  [ $(( $(date +%s) + wait_s )) -lt "$hard_stop" ] || break
  sleep "${BOT_TEST_SLEEP:-$wait_s}"
done
rm -f "$next"
exit "$rc"
