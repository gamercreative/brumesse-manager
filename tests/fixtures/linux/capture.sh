#!/usr/bin/env bash
# Capture the command output the Linux tests use. Read-only; needs no sudo. Run from this folder.
set -u
cp /proc/meminfo proc_meminfo.txt
cp /proc/cpuinfo proc_cpuinfo.txt
cp /etc/os-release os_release.txt
cat /sys/class/dmi/id/sys_vendor > dmi_sys_vendor.txt
cat /sys/class/dmi/id/product_name > dmi_product_name.txt
ip -j -4 addr show scope global > ip_j_addr.json
ss -Hltnp > ss_Hltnp.txt
tailscale ip -4 > tailscale_ip.txt
systemctl show ollama.service --no-pager -p LoadState -p ActiveState -p MainPID > systemctl_show_ollama.txt
systemctl show ollama.service --no-pager -p Environment > systemctl_show_ollama_env.txt
systemctl --user show hermes-gateway.service --no-pager -p LoadState -p ActiveState -p MainPID > systemctl_show_gateway.txt
inv=$(systemctl show ollama.service -p InvocationID --value)
journalctl _SYSTEMD_INVOCATION_ID="$inv" -o cat --no-pager -g 'server config' -n 1 > journal_server_config.txt
for f in /sys/class/hwmon/hwmon*/name /sys/class/hwmon/hwmon*/temp*_input; do echo "$f $(cat "$f" 2>/dev/null)"; done > hwmon.txt
ps -A -ww -o pid=,ppid=,etime=,rss=,command= > ps_A.txt
sed -i "s/$USER/me/g; s/$(hostname)/lab-main/g" *.txt
echo "Captured. Check the files for anything private before committing."
