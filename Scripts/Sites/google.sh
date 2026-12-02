#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

if [ ! -s "./result/surge/google-ip-ruleset.list" ]; then
    python3 ./Scripts/Others/google-ip.py || exit $?
fi

rule_set_urls=(
    "./Rules/google.list"
    "./result/surge/google-ip-ruleset.list"

    "rule/Surge/AMP/AMP.list"
    "rule/Surge/Android/Android.list"
    "rule/Surge/BardAI/BardAI.list"
    "rule/Surge/Chromecast/Chromecast.list"
    "rule/Surge/Gemini/Gemini.list"
    "rule/Surge/Google/Google.list"
    "rule/Surge/GoogleEarth/GoogleEarth.list"
    "rule/Surge/GoogleFCM/GoogleFCM.list"
    "rule/Surge/YouTube/YouTube.list"
    "rule/Surge/YouTubeMusic/YouTubeMusic.list"

    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Gemini.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Google.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/GoogleCN.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/GoogleEarth.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/GoogleFCM.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/YouTube.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/YouTubeMusic.list"
    "https://raw.githubusercontent.com/LM-Firefly/Rules/master/Global-Services/YouTube.list"
    "https://raw.githubusercontent.com/Loyalsoldier/surge-rules/release/ruleset/google.txt"
    "https://raw.githubusercontent.com/dler-io/Rules/main/Surge/Surge%203/Provider/Google%20FCM.list"
    "https://raw.githubusercontent.com/dler-io/Rules/main/Surge/Surge%203/Provider/Media/YouTube.list"
    "https://raw.githubusercontent.com/dler-io/Rules/main/Surge/Surge%203/Provider/Media/YouTube%20Music.list"
    "https://raw.githubusercontent.com/sve1r/Rules-For-Quantumult-X/main/Rules/Services/Google.list"
    "https://raw.githubusercontent.com/sve1r/Rules-For-Quantumult-X/main/Rules/Media/Foreign/YouTube.list"
)

domain_list_urls=(
    "https://www.google.com/supported_domains"
)

geosite_filenames=(
    "alphabet@all"
    "amp@all"
)

sites_common_handle "./result/surge/google-domain.list" "./result/surge/google-ruleset.list" "./result/list/google-site.list" "./result/sing-box/google-site.json" "./result/clash/google-site.yaml"
