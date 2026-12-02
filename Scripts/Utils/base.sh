#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

temp_dir=$(mktemp -d)
domain_raw_file="$temp_dir/domain.raw"
domain_raw_list_file="$temp_dir/domain.raw.list"
domain_list_file="$temp_dir/domain.list"
ruleset_raw_list_file="$temp_dir/ruleset.raw.list"
ruleset_list_file="$temp_dir/ruleset.list"
touch "$domain_raw_list_file" "$ruleset_raw_list_file"

function download_file() {
    url="$1"
    file_path="$2"

    if [ -f "$file_path" ]; then
        rm -f "$file_path"
    fi

    if [[ $url =~ ^https?:// ]]; then
        wget -q -O "$file_path" "$url"
    elif [ -f "$url" ]; then
        cat "$url" >"$file_path"
    elif [[ $url == *"/"* ]]; then
        cat "./dependence/ios_rule_script/$url" >"$file_path"
    else
        python3 ./Scripts/Utils/geosite.py "$url" >"$file_path"
    fi
}

function handle_rule_set_source() {
    url="$1"
    source_file_path="$2"
    domain_target_file_path="$3"
    ruleset_target_file_path="$4"

    download_file "$url" "$source_file_path"

    cmd=(python3 ./Scripts/Utils/surge_ruleset.py extract "$source_file_path")
    if [ -n "$domain_target_file_path" ]; then
        cmd+=(--domains-out "$domain_target_file_path")
    fi
    if [ -n "$ruleset_target_file_path" ]; then
        cmd+=(--rules-out "$ruleset_target_file_path")
    fi
    "${cmd[@]}"
}

function handle_rule_set_to_domain_list() {
    url="$1"
    source_file_path="$2"
    target_file_path="$3"

    handle_rule_set_source "$url" "$source_file_path" "$target_file_path" ""
}

function handle_rule_set() {
    url="$1"
    source_file_path="$2"
    target_file_path="$3"

    handle_rule_set_source "$url" "$source_file_path" "" "$target_file_path"
}

function sort_and_deduplicate() {
    source_file_path="$1"
    target_file_path="$2"

    python3 ./Scripts/Utils/surge_ruleset.py dedupe-domains "$source_file_path" --output "$target_file_path"
}

function handle_to_surge_domain_ruleset() {
    source_file_path="$1"
    target_file_path="$2"

    cat "$source_file_path" | grep -ve "^\." | awk '{print "DOMAIN,"$0}' >"$target_file_path"
    cat "$source_file_path" | grep -e "^\." | sed 's/^\.//' | awk '{print "DOMAIN-SUFFIX,"$0}' >>"$target_file_path"
}

function handle_to_surge_ruleset() {
    domain_source_file_path="$1"
    ruleset_source_file_path="$2"
    target_file_path="$3"
    excluded_domains_file_path="$4"
    if [ $# -ge 4 ]; then
        shift 4
    else
        shift $#
    fi

    cmd=(python3 ./Scripts/Utils/surge_ruleset.py build --output "$target_file_path")
    if [ -n "$domain_source_file_path" ] && [ -f "$domain_source_file_path" ]; then
        cmd+=(--domain-list "$domain_source_file_path")
    fi
    if [ -n "$ruleset_source_file_path" ] && [ -f "$ruleset_source_file_path" ]; then
        cmd+=(--rules "$ruleset_source_file_path")
    fi
    if [ -n "$excluded_domains_file_path" ] && [ -f "$excluded_domains_file_path" ]; then
        cmd+=(--excluded-domains "$excluded_domains_file_path")
    fi
    for rule_type in "$@"; do
        if [ -n "$rule_type" ]; then
            cmd+=(--exclude-type "$rule_type")
        fi
    done
    "${cmd[@]}"
}

function handle_to_common_domain_list() {
    source_file_path="$1"
    target_file_path="$2"

    cat "$source_file_path" | sed 's/^\.//' >"$target_file_path"
}

function handle_domain_list() {
    url="$1"
    source_file_path="$2"
    target_file_path="$3"

    download_file "$url" "$source_file_path"

    tr -d '\r' <"$source_file_path" | awk '
        {
            line = $0
            sub(/^[ \t]+/, "", line)
            sub(/[ \t]+$/, "", line)
            if (line == "" || line ~ /^(#|;|\/\/)/) {
                next
            }
            sub(/[ \t]*(#|;|\/\/).*$/, "", line)
            sub(/[ \t]+$/, "", line)
            if (line == "") {
                next
            }
            if (line ~ /^\./) {
                print "2\t" line
            } else {
                print "1\t" line
            }
        }
    ' >>"$target_file_path"
}

function handle_clash_domain_rule_providers() {
    url="$1"
    source_file_path="$2"
    target_file_path="$3"

    download_file "$url" "$source_file_path"

    grep "\-\ " $source_file_path | sed 's/"//g' | sed "s/'//g" | sed 's/- +//' | sed 's/- //' >>$target_file_path
}

function handle_to_sing_box_rule_set() {
    source_file_path="$1"
    target_file_path="$2"

    # 创建临时文件存储处理后的域名
    domain_file=$(mktemp)
    domain_suffix_file=$(mktemp)

    # 提取域名和域名后缀
    cat "$source_file_path" | grep -ve "^\." | grep -v "#" >"$domain_file"
    cat "$source_file_path" | grep -e "^\." | sed 's/^\.//' >"$domain_suffix_file"

    # 生成JSON格式
    echo '{' >"$target_file_path"
    echo '  "version": 1,' >>"$target_file_path"
    echo '  "rules": [' >>"$target_file_path"

    # Domain 规则
    echo '    {' >>"$target_file_path"
    echo '      "domain": [' >>"$target_file_path"
    if [ -s "$domain_file" ]; then
        sed 's/^/        "/;s/$/",/' "$domain_file" | sed '$s/,$//' >>"$target_file_path"
    fi
    echo '      ]' >>"$target_file_path"
    echo '    },' >>"$target_file_path"

    # Domain Suffix 规则
    echo '    {' >>"$target_file_path"
    echo '      "domain_suffix": [' >>"$target_file_path"
    if [ -s "$domain_suffix_file" ]; then
        sed 's/^/        "/;s/$/",/' "$domain_suffix_file" | sed '$s/,$//' >>"$target_file_path"
    fi
    echo '      ]' >>"$target_file_path"
    echo '    }' >>"$target_file_path"

    echo '  ]' >>"$target_file_path"
    echo '}' >>"$target_file_path"

    # 清理临时文件
    rm -f "$domain_file" "$domain_suffix_file"
}

function handle_to_clash_domain_rule_providers() {
    source_file_path="$1"
    target_file_path="$2"

    # 写入文件头
    echo 'payload:' >"$target_file_path"

    # 使用 awk 来处理文件内容
    # - 如果行以 '.' 开头 (正则表达式 /^\./)
    #   则输出 '  - "+<原内容>"'
    # - 否则
    #   输出 '  - "<原内容>"'
    awk '
    {
        if ($0 ~ /^\./) {
            print "  - \"+" $0 "\""
        } else {
            print "  - \"" $0 "\""
        }
    }' "$source_file_path" >>"$target_file_path"
}
