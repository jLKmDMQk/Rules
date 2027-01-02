/ip firewall address-list remove [/ip firewall address-list find list=telegram-ip-list]
/ip firewall address-list
add address="91.105.192.0/23" disabled=no list=telegram-ip-list
add address="91.108.4.0/22" disabled=no list=telegram-ip-list
add address="91.108.8.0/21" disabled=no list=telegram-ip-list
add address="91.108.16.0/21" disabled=no list=telegram-ip-list
add address="91.108.56.0/22" disabled=no list=telegram-ip-list
add address="95.161.64.0/20" disabled=no list=telegram-ip-list
add address="149.154.160.0/20" disabled=no list=telegram-ip-list
add address="185.76.151.0/24" disabled=no list=telegram-ip-list
/ipv6 firewall address-list remove [/ipv6 firewall address-list find list=telegram-ip-list]
/ipv6 firewall address-list
add address="2001:67c:4e8::/48" disabled=no list=telegram-ip-list
add address="2001:b28:f23c::/47" disabled=no list=telegram-ip-list
add address="2001:b28:f23f::/48" disabled=no list=telegram-ip-list
add address="2a0a:f280::/32" disabled=no list=telegram-ip-list
