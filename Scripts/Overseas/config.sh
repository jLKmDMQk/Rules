#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

rule_set_urls=(
    "https://raw.githubusercontent.com/jLKmDMQk/Rules/master/Rules/cryptocurrency.list"

    "rule/Surge/BardAI/BardAI.list"
    "rule/Surge/Claude/Claude.list"
    "rule/Surge/Copilot/Copilot.list"
    "rule/Surge/Cryptocurrency/Cryptocurrency.list"
    "rule/Surge/Gemini/Gemini.list"
    "rule/Surge/OKX/OKX.list"
    "rule/Surge/OpenAI/OpenAI.list"

    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Binance.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Crypto.list"
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Porn.list"
    "https://raw.githubusercontent.com/LM-Firefly/Rules/master/PROXY/Porn.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/Binance.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/CBWallet.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/Crypto.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/Kraken.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/MEXC.list"
    "https://raw.githubusercontent.com/StricklandF/Filter/main/TrustWallet.list"
    "https://ruleset.skk.moe/List/non_ip/ai.conf"
)

domain_list_urls=(
    "https://raw.githubusercontent.com/Loyalsoldier/surge-rules/release/gfw.txt"
)

geosite_filenames=(
    "category-ai-!cn@!cn"
    "category-browser-!cn@!cn"
    "category-cas@!cn"
    "category-cryptocurrency@!cn"
    "category-ecommerce@!cn"
    "category-entertainment@!cn"
    "category-ipfs@!cn"
    "category-media@!cn"
    "category-porn@!cn"
    "category-scholar-!cn@!cn"
    "category-social-media-!cn@!cn"

    "cloudflare@!cn"
    "docker@!cn"
    "gitbook@!cn"
    "github@!cn"
    "gitlab@!cn"
    "google@!cn"
    "jetbrains-ai@!cn"
    "jetbrains@!cn"
    "openai@!cn"
    "stackexchange@!cn"
)

excluded_geosite_filenames=(
    "apple@all"
)
