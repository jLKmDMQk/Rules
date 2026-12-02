#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

if [ ! -s "./result/surge/cloudflare-ip-ruleset.list" ]; then
    python3 ./Scripts/Others/cloudflare-ip.py || exit $?
fi

rule_set_urls=(
    "./Rules/cloudflare.list"
    "./result/surge/cloudflare-ip-ruleset.list"

    "rule/Surge/Cloudflare/Cloudflare.list"

    "https://raw.githubusercontent.com/LM-Firefly/Rules/master/PROXY/Cloudflare.list"
    "https://raw.githubusercontent.com/sve1r/Rules-For-Quantumult-X/main/Rules/Services/Cloudflare.list"
)

geosite_filenames=(
    "cloudflare@all"
)

sites_common_handle "./result/surge/cloudflare-domain.list" "./result/surge/cloudflare-ruleset.list" "./result/list/cloudflare-site.list" "./result/sing-box/cloudflare-site.json" "./result/clash/cloudflare-site.yaml"
