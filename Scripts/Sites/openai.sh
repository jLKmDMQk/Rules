#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

if [ ! -s "./result/surge/openai-ip-ruleset.list" ]; then
    python3 ./Scripts/Others/ai-ip.py || exit $?
fi

rule_set_urls=(
    "./Rules/openai.list"
    "./result/surge/openai-ip-ruleset.list"
)

geosite_filenames=(
    "openai@all"
)

sites_common_handle "./result/surge/openai-domain.list" "./result/surge/openai-ruleset.list" "./result/list/openai-site.list" "./result/sing-box/openai-site.json" "./result/clash/openai-site.yaml"
