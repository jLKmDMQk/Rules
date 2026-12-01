#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

source ./Scripts/Utils/base.sh
source ./Scripts/Utils/common.sh

rule_set_urls=(
    "https://raw.githubusercontent.com/jLKmDMQk/Rules/master/Rules/cryptocurrency.list"

    "rule/Surge/Cryptocurrency/Cryptocurrency.list"
    "rule/Surge/OKX/OKX.list"

    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Binance.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Crypto.list"
    "https://raw.githubusercontent.com/LM-Firefly/Rules/master/Domestic-Services/8btc.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/Binance.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/CBWallet.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/Crypto.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/Kraken.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/MEXC.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/TrustWallet.list"
)

geosite_filenames=(
    "category-cryptocurrency@all"
)

sites_common_handle "./result/surge/cryptocurrency-domain.list" "./result/surge/cryptocurrency-ruleset.list" "./result/list/cryptocurrency-site.list"
