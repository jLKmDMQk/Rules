#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

scripts=(
    "China/china.sh"
    "China/china-max.sh"
    "Overseas/overseas.sh"

    "Others/ai-ip.py"
    "Others/apns-ip.py"
    "Others/cloudflare-ip.py"
    "Others/google-ip.py"
    "Others/lan-ip.py"
    "Others/telegram-ip.py"

    "Sites/360.sh"
    "Sites/ai.sh"
    "Sites/alibaba.sh"
    "Sites/always-real-ip.sh"
    "Sites/anthropic.sh"
    "Sites/apns.sh"
    "Sites/apple.sh"
    "Sites/baidu.sh"
    "Sites/bilibili.sh"
    "Sites/bytedance.sh"
    "Sites/cloudflare.sh"
    "Sites/cryptocurrency.sh"
    "Sites/google.sh"
    "Sites/lan.sh"
    "Sites/openai.sh"
    "Sites/porn.sh"
    "Sites/speedtest.sh"
    "Sites/telegram.sh"
    "Sites/tencent.sh"
    "Sites/whatsapp.sh"

    "Others/Github.py"
    "Others/SharePoint.py"
    "Others/china-ip.sh"
    "Others/cernet.sh"
    "Others/cmcc-ip.sh"
    "Others/unicom_cnc-ip.sh"
    "Others/local-dns-mapping.py"
)

pip3 install -r ./Scripts/requirements.txt

mkdir -p ./dependence
git clone --depth=1 https://github.com/v2fly/domain-list-community.git ./dependence/domain-list-community
git clone --depth=1 https://github.com/blackmatrix7/ios_rule_script.git ./dependence/ios_rule_script

for script in "${scripts[@]}"; do
    script_file="./Scripts/$script"
    chmod +x "$script_file"
    "$script_file" || exit $?
done
