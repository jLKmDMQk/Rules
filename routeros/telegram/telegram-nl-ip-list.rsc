/ip firewall address-list remove [/ip firewall address-list find list=telegram-nl-ip-list]
/ip firewall address-list
add address="91.108.4.0/22" disabled=no list=telegram-nl-ip-list
add address="91.108.8.0/22" disabled=no list=telegram-nl-ip-list
add address="91.108.58.0/23" disabled=no list=telegram-nl-ip-list
add address="95.161.64.0/20" disabled=no list=telegram-nl-ip-list
add address="149.154.160.0/21" disabled=no list=telegram-nl-ip-list
/ipv6 firewall address-list remove [/ipv6 firewall address-list find list=telegram-nl-ip-list]
/ipv6 firewall address-list
add address="2001:67c:4e8::/48" disabled=no list=telegram-nl-ip-list
