# The system of the operator's stick (issue 1780): Ubuntu 26.04, Xorg, openbox and Chrome, nothing else.
FROM ubuntu:26.04
ENV DEBIAN_FRONTEND=noninteractive
RUN rm -f /usr/sbin/policy-rc.d \
 && apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
 && install -d /etc/apt/keyrings \
 && curl -fsSL https://dl.google.com/linux/linux_signing_key.pub | gpg --dearmor -o /etc/apt/keyrings/google-chrome.gpg \
 && echo 'deb [arch=amd64 signed-by=/etc/apt/keyrings/google-chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main' \
      > /etc/apt/sources.list.d/google-chrome.list \
 && apt-get update
# rootfs first: the start script and the modules list go into the initramfs that the kernel package makes.
COPY rootfs/ /
RUN apt-get install -y --no-install-recommends -o Dpkg::Options::=--force-confold \
      linux-image-generic linux-firmware initramfs-tools busybox-initramfs zstd \
      systemd-sysv systemd-resolved systemd-timesyncd dbus dbus-user-session libpam-systemd udev kmod sudo tzdata locales \
      iproute2 iputils-ping openssh-server less nano procps usbutils pciutils util-linux \
      xserver-xorg-core xserver-xorg-legacy xserver-xorg-input-libinput xinit x11-xserver-utils x11-xkb-utils xkb-data \
      libgl1-mesa-dri libegl-mesa0 openbox scrot fonts-noto-core fonts-noto-color-emoji \
      google-chrome-stable shim-signed grub-efi-amd64-signed
RUN set -eu; \
    userdel -r ubuntu 2>/dev/null || true; \
    useradd -m -s /bin/bash -G sudo,adm,systemd-journal,video,render,input,audio newlevel; \
    printf 'newlevel:newlevel\nroot:newlevel\n' | chpasswd; \
    echo 'newlevel ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/newlevel; chmod 0440 /etc/sudoers.d/newlevel; \
    echo 'PasswordAuthentication yes' > /etc/ssh/sshd_config.d/10-operator.conf; \
    ln -sf /usr/share/zoneinfo/Europe/Bratislava /etc/localtime; echo Europe/Bratislava > /etc/timezone; \
    printf 'allowed_users=anybody\nneeds_root_rights=auto\n' > /etc/X11/Xwrapper.config; \
    chmod 0755 /usr/local/bin/* /usr/local/sbin/* /etc/initramfs-tools/hooks/stick; \
    systemctl enable operator.service operator-data.service operator-keep.timer systemd-networkd systemd-resolved ssh.service; \
    systemctl disable ssh.socket || true; \
    systemctl mask systemd-networkd-wait-online.service apt-daily.timer apt-daily-upgrade.timer e2scrub_all.timer fstrim.timer \
      man-db.timer dpkg-db-backup.timer motd-news.timer sleep.target suspend.target hibernate.target getty@tty1.service; \
    systemctl set-default multi-user.target; \
    rm -f /etc/ssh/ssh_host_* /etc/fstab; : > /etc/machine-id; touch /etc/fstab; \
    update-initramfs -u -k all; \
    apt-get clean; rm -rf /var/lib/apt/lists/* /var/log/* /tmp/*
