#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

if [ ! -s "./result/surge/telegram-ip-ruleset.list" ]; then
    python3 ./Scripts/Others/telegram-ip.py || exit $?
fi

rule_set_urls=(
    "./Rules/telegram.list"
    "./result/surge/telegram-ip-ruleset.list"
)

geosite_filenames=(
    "telegram@all"
)

sites_common_handle "./result/surge/telegram-domain.list" "./result/surge/telegram-ruleset.list" "./result/list/telegram-site.list" "./result/sing-box/telegram-site.json" "./result/clash/telegram-site.yaml"
