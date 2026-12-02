#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

rule_set_urls=(
    "./Rules/whatsapp.list"
)

geosite_filenames=(
    "whatsapp@all"
)

sites_common_handle "./result/surge/whatsapp-domain.list" "./result/surge/whatsapp-ruleset.list" "./result/list/whatsapp-site.list" "./result/sing-box/whatsapp-site.json" "./result/clash/whatsapp-site.yaml"
