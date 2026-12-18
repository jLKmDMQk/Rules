/ip firewall address-list remove [/ip firewall address-list find list=apns-ip-list]
/ip firewall address-list
add address="17.57.144.0/22" disabled=no list=apns-ip-list
add address="17.188.20.0/23" disabled=no list=apns-ip-list
add address="17.188.128.0/18" disabled=no list=apns-ip-list
add address="17.242.13.0/28" disabled=no list=apns-ip-list
add address="17.242.218.128/28" disabled=no list=apns-ip-list
add address="17.249.0.0/16" disabled=no list=apns-ip-list
add address="17.252.0.0/16" disabled=no list=apns-ip-list
/ipv6 firewall address-list remove [/ipv6 firewall address-list find list=apns-ip-list]
/ipv6 firewall address-list
add address="2403:300:986::/64" disabled=no list=apns-ip-list
add address="2403:300:a42::/48" disabled=no list=apns-ip-list
add address="2403:300:a51::/48" disabled=no list=apns-ip-list
add address="2620:149:a44::/48" disabled=no list=apns-ip-list
add address="2a01:b740:980:300::/64" disabled=no list=apns-ip-list
add address="2a01:b740:a42::/48" disabled=no list=apns-ip-list
