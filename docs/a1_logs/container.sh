#!/bin/bash
# Container preparation (not part of the README): a stock ubuntu:24.04 image has no sudo and no ordinary user, so
# this adds sudo and a user "tester" with passwordless sudo, as on a fresh desktop install. Then the README steps.
set -u
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null && apt-get install -y -qq sudo >/dev/null
useradd -m -d /work/tester -s /bin/bash tester
echo "tester ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/tester
su - tester -c "MODE=$MODE bash /acc/readme_steps.sh"
