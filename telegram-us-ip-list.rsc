/ip firewall address-list remove [/ip firewall address-list find list=telegram-us-ip-list]
/ip firewall address-list
add address="91.108.12.0/22" disabled=no list=telegram-us-ip-list
add address="149.154.172.0/22" disabled=no list=telegram-us-ip-list
/ipv6 firewall address-list remove [/ipv6 firewall address-list find list=telegram-us-ip-list]
/ipv6 firewall address-list
add address="2001:b28:f23d::/48" disabled=no list=telegram-us-ip-list
