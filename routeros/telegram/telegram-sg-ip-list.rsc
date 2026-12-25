/ip firewall address-list remove [/ip firewall address-list find list=telegram-sg-ip-list]
/ip firewall address-list
add address="91.108.16.0/22" disabled=no list=telegram-sg-ip-list
add address="91.108.56.0/23" disabled=no list=telegram-sg-ip-list
add address="149.154.168.0/22" disabled=no list=telegram-sg-ip-list
/ipv6 firewall address-list remove [/ipv6 firewall address-list find list=telegram-sg-ip-list]
/ipv6 firewall address-list
add address="2001:b28:f23f::/48" disabled=no list=telegram-sg-ip-list
