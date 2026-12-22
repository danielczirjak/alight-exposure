#!/bin/zsh
# Shots loop for the Tidewatch game trial: gives the seats eyes.
# Watches the result repo; after every new commit renders the committed game with the host's
# headless Chrome into result/shots/<short-sha>/ with an INDEX.md, and points shots/latest at it.
# Never commits, never changes the repo's files, never touches band-work.
REPO=${REPO:-$HOME/alight-run/game-trial/result}
HERE=${0:A:h}/shots
SHOTS=$REPO/shots
WORK=$(mktemp -d /tmp/tw-loop.XXXX)
INTERVAL=${INTERVAL:-15}
mkdir -p $SHOTS
# Keep the pictures out of commits without touching tracked files.
grep -qx 'shots/' $REPO/.git/info/exclude 2>/dev/null || echo 'shots/' >> $REPO/.git/info/exclude
last=""
while true; do
  sha=$(git -C $REPO rev-parse --short HEAD 2>/dev/null)
  if [ -n "$sha" ] && [ "$sha" != "$last" ] && [ ! -f $SHOTS/$sha/INDEX.md ]; then
    subject=$(git -C $REPO log -1 --format=%s $sha)
    echo "$(date +%H:%M:%S) shooting $sha: $subject"
    rm -rf $WORK/c && mkdir -p $WORK/c $SHOTS/$sha.tmp
    git -C $REPO archive $sha game | tar -x -C $WORK/c
    if node $HERE/plan.js $WORK/c/game > $WORK/plan.json 2>$WORK/plan.err \
       && node $HERE/shoot.mjs $WORK/c/game $WORK/plan.json $SHOTS/$sha.tmp "commit $sha ($subject)" 2>$WORK/shoot.err; then
      rm -rf $SHOTS/$sha && mv $SHOTS/$sha.tmp $SHOTS/$sha
    else
      { echo "# Shots of commit $sha failed"; echo; echo '```'; cat $WORK/plan.err $WORK/shoot.err | tail -30; echo '```'; } > $SHOTS/$sha.tmp/INDEX.md
      rm -rf $SHOTS/$sha && mv $SHOTS/$sha.tmp $SHOTS/$sha
    fi
    ln -sfn $sha $SHOTS/latest
    { echo "$sha"; echo "$subject"; echo "made $(date '+%Y-%m-%d %H:%M:%S')"; } > $SHOTS/LATEST.txt
    echo "$(date +%H:%M:%S) done $sha"
  fi
  last=$sha
  sleep $INTERVAL
done
