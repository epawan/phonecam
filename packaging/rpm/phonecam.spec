# Built in CI from the release tarball:  rpmbuild -bb --define "pc_version 0.3.0" --define "pc_tag v0.3.0" phonecam.spec
# Source0 = phonecam-<tag>-linux.tar.gz   Source1 = scrcpy-server-v5.0.1
%global debug_package %{nil}
Name:           phonecam
Version:        %{pc_version}
Release:        %{?pc_release}%{!?pc_release:1}%{?dist}
Summary:        Use an Android phone as a webcam
License:        MIT
URL:            https://github.com/epawan/phonecam
Source0:        phonecam-%{pc_tag}-linux.tar.gz
Source1:        scrcpy-server
BuildArch:      noarch
Requires:       python3 >= 3.11
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       gstreamer1-plugins-base
Requires:       gstreamer1-plugins-good
Requires:       gstreamer1-plugins-bad-free
# gstreamer1-plugin-libav (H.264 decode) and v4l2loopback come from RPM Fusion (free):
#   sudo dnf install https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm
Requires:       gstreamer1-plugin-libav
Requires:       android-tools
Recommends:     v4l2loopback
Recommends:     akmod-v4l2loopback
Recommends:     libnotify

%description
PhoneCam streams the phone camera over USB (or Wi-Fi, with automatic failover) into a
v4l2loopback virtual camera that Meet, Zoom and other apps can use. Includes the daemon,
a GTK4 window and the pinned scrcpy-server 5.0.1.

%prep
%setup -q -n phonecam-%{pc_tag}

%install
bash packaging/stage-linux.sh . %{buildroot} %{SOURCE1} /usr

%post
if modinfo v4l2loopback >/dev/null 2>&1 && ! lsmod | grep -q '^v4l2loopback'; then
  modprobe v4l2loopback >/dev/null 2>&1 || :
fi
gtk-update-icon-cache -q -t /usr/share/icons/hicolor >/dev/null 2>&1 || :
update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || :
exit 0

%postun
gtk-update-icon-cache -q -t /usr/share/icons/hicolor >/dev/null 2>&1 || :
update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || :
exit 0

%files
%license /usr/share/doc/phonecam/LICENSE
%doc /usr/share/doc/phonecam/README.md
%doc /usr/share/doc/phonecam/THIRD_PARTY_NOTICES.md
/usr/bin/phonecam
/usr/bin/phonecam-gui
/usr/lib/phonecam
/usr/share/applications/phonecam.desktop
/usr/share/icons/hicolor/scalable/apps/phonecam.svg
/usr/share/phonecam
%config(noreplace) /etc/modprobe.d/phonecam.conf
%config(noreplace) /etc/modules-load.d/phonecam.conf

%changelog
* Thu Dec 10 2026 PhoneCam maintainers <noreply@users.noreply.github.com> - %{version}-1
- Release build
