#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

if [ ! -s "./result/surge/apns-ip-ruleset.list" ]; then
    python3 ./Scripts/Others/apns-ip.py || exit $?
fi

rule_set_urls=(
    "./Rules/apns.list"
    "./result/surge/apns-ip-ruleset.list"
)

sites_common_handle "./result/surge/apns-domain.list" "./result/surge/apns-ruleset.list" "./result/list/apns-site.list" "./result/sing-box/apns-site.json" "./result/clash/apns-site.yaml"
