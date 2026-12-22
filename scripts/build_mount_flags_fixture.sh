#!/bin/sh
set -eu
d=$1
root="$d/flags-$2"
mkdir -p "$root"
mount -t tmpfs tmpfs "$root"
trap 'umount -R "$root"; rmdir "$root"' EXIT
for n in src go modules work tmp proc dev; do mkdir -p "$root/$n"; done
cp "$d/audit" "$root/audit-launcher"
mount --bind "$root/audit-launcher" "$root/audit-launcher"
mount -o remount,bind,ro "$root/audit-launcher"
for n in src go modules; do
 mount --bind "$d/$n" "$root/$n"
 mount -o remount,bind,ro "$root/$n"
done
mount -t proc -o ro proc "$root/proc"
mount -t tmpfs -o "size=1m,nr_inodes=65536,$3" tmpfs "$root/tmp"
mount --bind "$root/tmp" "$root/work"
for n in null zero random urandom; do
 touch "$root/dev/$n"
 mount --bind "/dev/$n" "$root/dev/$n"
done
mount -o remount,bind,ro "$root"
set +e
chroot "$root" /audit-launcher build /go/ok
r=$?
set -e
test "$r" = "$4"
