/ip firewall address-list remove [/ip firewall address-list find list=lan-ip-list]
/ip firewall address-list
add address="0.0.0.0/8" disabled=no list=lan-ip-list
add address="10.0.0.0/8" disabled=no list=lan-ip-list
add address="100.64.0.0/10" disabled=no list=lan-ip-list
add address="127.0.0.0/8" disabled=no list=lan-ip-list
add address="169.254.0.0/16" disabled=no list=lan-ip-list
add address="172.16.0.0/12" disabled=no list=lan-ip-list
add address="192.0.0.0/24" disabled=no list=lan-ip-list
add address="192.0.2.0/24" disabled=no list=lan-ip-list
add address="192.88.99.0/24" disabled=no list=lan-ip-list
add address="192.168.0.0/16" disabled=no list=lan-ip-list
add address="198.51.100.0/24" disabled=no list=lan-ip-list
add address="203.0.113.0/24" disabled=no list=lan-ip-list
add address="224.0.0.0/3" disabled=no list=lan-ip-list
/ipv6 firewall address-list remove [/ipv6 firewall address-list find list=lan-ip-list]
/ipv6 firewall address-list
add address="::/127" disabled=no list=lan-ip-list
add address="64:ff9b:1::/48" disabled=no list=lan-ip-list
add address="100::/63" disabled=no list=lan-ip-list
add address="2001:2::/48" disabled=no list=lan-ip-list
add address="2001:db8::/32" disabled=no list=lan-ip-list
add address="3fff::/20" disabled=no list=lan-ip-list
add address="5f00::/16" disabled=no list=lan-ip-list
add address="fc00::/7" disabled=no list=lan-ip-list
add address="fe80::/9" disabled=no list=lan-ip-list
add address="ff00::/8" disabled=no list=lan-ip-list
