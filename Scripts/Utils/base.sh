#!/usr/bin/env bash
export PATH=$PATH:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin:~/bin

temp_dir=$(mktemp -d)
domain_raw_file="$temp_dir/domain.raw"
domain_raw_list_file="$temp_dir/domain.raw.list"
domain_list_file="$temp_dir/domain.list"

function download_file() {
    url="$1"
    file_path="$2"

    if [ -f "$file_path" ]; then
        rm -f "$file_path"
    fi

    if [[ $url =~ ^https?:// ]]; then
        wget -q -O "$file_path" "$url"
    elif [[ $url == *"/"* ]]; then
        cat "./dependence/ios_rule_script/$url" >"$file_path"
    else
        python3 ./Scripts/Utils/geosite.py "$url" >"$file_path"
    fi
}

function handle_rule_set_to_domain_list() {
    url="$1"
    source_file_path="$2"
    target_file_path="$3"

    download_file "$url" "$source_file_path"

    tr -d '\r' <"$source_file_path" | awk '
        {
            line = $0
            sub(/^[ \t]+/, "", line)
            if (line == "" || line ~ /^(#|;|\/\/)/) {
                next
            }
            sub(/^-[ \t]+/, "", line)
            gsub(/^["'\'']|["'\'']$/, "", line)
            n = split(line, parts, ",")
            if (n < 2) {
                next
            }
            rule_type = toupper(parts[1])
            gsub(/^[ \t]+|[ \t]+$/, "", rule_type)
            domain = parts[2]
            sub(/[ \t]*#.*/, "", domain)
            gsub(/^[ \t]+|[ \t]+$/, "", domain)
            if (domain == "") {
                next
            }
            if (rule_type == "DOMAIN-SUFFIX" || rule_type == "HOST-SUFFIX") {
                print "2\t." domain
            } else if (rule_type == "DOMAIN" || rule_type == "HOST") {
                print "1\t" domain
            }
        }
    ' >>"$target_file_path"
}

function handle_rule_set() {
    url="$1"
    source_file_path="$2"
    target_file_path="$3"

    download_file "$url" "$source_file_path"

    # ruleset
    cat $source_file_path | grep "PROCESS-NAME," | awk -F',' '{print "1\t"$1","$2}' >>$target_file_path
    cat $source_file_path | grep "DOMAIN-KEYWORD," | awk -F',' '{print "3\t"$1","$2}' >>$target_file_path
    cat $source_file_path | grep "USER-AGENT," | awk -F',' '{print "2\t"$1","$2}' >>$target_file_path
}

function sort_and_deduplicate() {
    source_file_path="$1"
    target_file_path="$2"

    cat $source_file_path | sort | cut -f2- | uniq | sed '/^\s*$/d' | sed '/^$/d' >$target_file_path
}

function handle_to_surge_domain_ruleset() {
    source_file_path="$1"
    target_file_path="$2"

    cat "$source_file_path" | grep -ve "^\." | awk '{print "DOMAIN,"$0}' >$target_file_path
    cat "$source_file_path" | grep -e "^\." | sed 's/^\.//' | awk '{print "DOMAIN-SUFFIX,"$0}' >>$target_file_path
}

function handle_to_common_domain_list() {
    source_file_path="$1"
    target_file_path="$2"

    cat "$source_file_path" | sed 's/^\.//' >$target_file_path
}

function handle_domain_list() {
    url="$1"
    source_file_path="$2"
    target_file_path="$3"

    download_file "$url" "$source_file_path"

    cat $source_file_path | grep -ve "^\." | grep -v "#" | awk '{print "1\t"$0}' >>$target_file_path
    cat $source_file_path | grep -e "^\." | awk '{print "2\t"$0}' >>$target_file_path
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
