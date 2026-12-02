#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

if [ ! -s "./result/surge/anthropic-ip-ruleset.list" ]; then
    python3 ./Scripts/Others/ai-ip.py || exit $?
fi

rule_set_urls=(
    "./Rules/anthropic.list"
    "./result/surge/anthropic-ip-ruleset.list"

    "rule/Surge/Anthropic/Anthropic.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Claude.list"
)

geosite_filenames=(
    "anthropic@all"
)

sites_common_handle "./result/surge/anthropic-domain.list" "./result/surge/anthropic-ruleset.list" "./result/list/anthropic-site.list" "./result/sing-box/anthropic-site.json" "./result/clash/anthropic-site.yaml"
