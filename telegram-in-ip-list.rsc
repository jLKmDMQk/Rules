/ip firewall address-list remove [/ip firewall address-list find list=telegram-in-ip-list]
/ip firewall address-list
add address="91.108.20.0/22" disabled=no list=telegram-in-ip-list
/ipv6 firewall address-list remove [/ipv6 firewall address-list find list=telegram-in-ip-list]
/ipv6 firewall address-list
add address="2001:b28:f23c::/48" disabled=no list=telegram-in-ip-list
