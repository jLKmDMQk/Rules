#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

if [ ! -s "./result/surge/lan-ip-ruleset.list" ]; then
    python3 ./Scripts/Others/lan-ip.py || exit $?
fi

iana_zones_file="$temp_dir/iana-lan-zones.list"
python3 ./Scripts/Utils/iana_lan_zones.py --output "$iana_zones_file" || exit $?

rule_set_urls=(
    "./Rules/lan-rules.list"
    "$iana_zones_file"
    "./result/surge/lan-ip-ruleset.list"
)

sites_common_handle "./result/surge/lan-domain.list" "./result/surge/lan-ruleset.list" "./result/list/lan-site.list" "./result/sing-box/lan-site.json" "./result/clash/lan-site.yaml"
