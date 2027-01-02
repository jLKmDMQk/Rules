/ip firewall address-list remove [/ip firewall address-list find list=telegram-fi-ip-list]
/ip firewall address-list
add address="91.105.192.0/23" disabled=no list=telegram-fi-ip-list
add address="185.76.151.0/24" disabled=no list=telegram-fi-ip-list
/ipv6 firewall address-list remove [/ipv6 firewall address-list find list=telegram-fi-ip-list]
/ipv6 firewall address-list
add address="2a0a:f280::/32" disabled=no list=telegram-fi-ip-list
