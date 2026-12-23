#!/usr/bin/env bash
# Tries the installer on a clean, throwaway virtual machine:
#
#   scripts/vm-test.sh [--keep] IMAGE SCENARIO...
#   scripts/vm-test.sh --make-releases
#
#   IMAGE      ubuntu-24.04, ubuntu-26.04, debian-12 or debian-13 (amd64)
#   SCENARIO   one or more scenarios of scripts/vm_test_driver.py, such as install; they follow each other on
#              the same machine
#   --keep     leaves the machine running at the end, and says how to enter and stop it
#   --make-releases   makes the releases below and ends. Without it they are made when they are not there yet
#
# The machine is made from the distribution's official cloud image, compared with its published checksum. It
# installs the commit that is checked out here, with the command that people use. That needs no public release:
# the script builds them from a scratch copy and the machine serves them to itself, under the addresses of
# GitHub and antoniobruchi.dev, which only that machine sees like that. They are this commit as 0.2.0, the same as
# 0.2.1, and as 0.2.2 and 0.2.3 one whose repo manager does not start. There is also the folder of the tag v0.1.0, from
# which Eyeball was installed before it had releases. All the rest comes from the internet: uv, Python, the
# libraries, system packages.
#
# The machine cannot reach this computer or its local network: QEMU runs in a network namespace of its own,
# made by pasta, with a filter. No step here needs sudo or changes this computer.
#
# Everything is kept in VM_TEST_DIR (~/.cache/eyeball-vm unless you set it); the results of a run are in its folder runs/.
# The machine's disk is deleted at the end. The images, releases, downloads and results stay, and nothing deletes
# them: when no machine runs, delete what you like of that folder, or all of it. At most two machines run at a time:
# each takes 4 GB of memory.
#
# Needs qemu-system-x86, qemu-utils, cloud-image-utils, passt, nftables, openssl, and what
# scripts/build-release.sh needs.
set -euo pipefail
unset CDPATH

STORE="${VM_TEST_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/eyeball-vm}"
VERSION=0.2.0 NEWER=0.2.1 BROKEN=0.2.2 BROKEN_TOO=0.2.3 OLD=0.1.0 # as in the driver
MEMORY_MB=4096 PROCESSORS=4 DISK=20G
NEEDED_MEMORY_MB=6000 NEEDED_DISK_GB=15 # free here, before a machine starts
# What the machine serves to itself, see vm_test_server.py. The last two are where uv downloads from.
SERVED=(github.com antoniobruchi.dev releases.astral.sh files.pythonhosted.org)
FETCH=(curl -fsSL --proto '=https' --proto-redir '=https' --retry 3)

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(dirname "$HERE")"

say() { printf '== %s\n' "$*"; }
die() { printf 'vm-test: %s\n' "$*" >&2; exit 1; }
usage() { sed -n '2,/^set -/{/^set -/d;s/^# \{0,1\}//;p}' "${BASH_SOURCE[0]}"; }

# --- the image ---

# Sets BASE to the image file, after comparing it with the checksum its publisher shows now.
get_image() {
  local folder file tool sums sum
  case "$1" in
    ubuntu-24.04 | ubuntu-26.04)
      folder="https://cloud-images.ubuntu.com/releases/${1#ubuntu-}/release"
      file="$1-server-cloudimg-amd64.img" tool=sha256sum sums=SHA256SUMS ;;
    debian-12) folder=https://cloud.debian.org/images/cloud/bookworm/latest file=debian-12-generic-amd64.qcow2 tool=sha512sum sums=SHA512SUMS ;;
    debian-13) folder=https://cloud.debian.org/images/cloud/trixie/latest file=debian-13-generic-amd64.qcow2 tool=sha512sum sums=SHA512SUMS ;;
    *) die "unknown image: $1" ;;
  esac
  sum="$("${FETCH[@]}" "$folder/$sums" | awk -v file="$file" '{ sub(/^\*/, "", $2) } $2 == file { print $1 }')"
  [[ "$sum" =~ ^[0-9a-f]{64,128}$ ]] || die "no published checksum for $file"
  BASE="$STORE/images/$1-${sum:0:12}.qcow2"
  if [ ! -f "$BASE" ]; then
    say "Downloading $folder/$file"
    "${FETCH[@]}" -C - -o "$BASE.part" "$folder/$file" # goes on where an earlier try stopped
    mv -- "$BASE.part" "$BASE"
  fi
  if ! printf '%s  %s\n' "$sum" "$BASE" | "$tool" -c --status -; then
    rm -f -- "${BASE:?}"
    die "$file does not match its published checksum, so it was deleted"
  fi
  say "Image $file matches $folder/$sums (${sum:0:16}...)"
}

# --- the releases ---

# In the scratch copy: names VERSION in every place that build-release.sh compares, and commits.
commit_version() { # commit_version WORK VERSION
  sed -i "s/^VERSION=\".*\"\$/VERSION=\"$2\"/" "$1/scripts/install.sh"
  sed -i "s/^version = \".*\"\$/version = \"$2\"/" "$1/pyproject.toml"
  sed -i "0,/^  \"version\": \".*\"/s//  \"version\": \"$2\"/" "$1/web/package.json"
  sed -i "/^name = \"eyeball\"\$/{n;s/^version = \".*\"\$/version = \"$2\"/}" "$1/uv.lock"
  printf '\n## [%s]\n\n- Only for a test.\n' "$2" >>"$1/CHANGELOG.md"
  git -C "$1" -c user.name=tester -c user.email=tester@example.com -c commit.gpgsign=false \
    commit -qam "scratch: version $2"
}

# Everything else about this one works, so that only the start of its manager can show what is wrong.
break_manager() {
  local file="$1/src/eyeball/manager.py" first='    """`eyeball manager`: serve until told to stop."""'
  [ "$(grep -cxF "$first" "$file")" = 1 ] || die "src/eyeball/manager.py no longer has the line this looks for"
  sed -i "s/^    \"\"\"\`eyeball manager\`: serve until told to stop.\"\"\"\$/&\n    raise RuntimeError(\"scratch: this manager does not start\")/" "$file"
}

# Sets RELEASE to a folder with what GitHub and the site would serve for the four versions.
make_releases() {
  local commit work served version what
  commit="$(git -C "$REPO" rev-parse HEAD)"
  # Named after what goes into it, so that another commit that changes none of that has the same.
  what="$(git -C "$REPO" ls-tree -r "$commit" -- src web scripts/install.sh scripts/build-release.sh pyproject.toml uv.lock README.md CHANGELOG.md)"
  RELEASE="$STORE/release/$({ printf '%s\n' "$what"; declare -f commit_version break_manager make_releases make_certificate; } | sha256sum | cut -c1-16)"
  if [ -f "$RELEASE/done" ]; then
    say "Releases of what is in ${commit:0:12}, made earlier"
    openssl x509 -checkend 86400 -noout -in "$RELEASE/cert.pem" >/dev/null || make_certificate
    return 0
  fi
  say "Making releases of ${commit:0:12} in a scratch copy"
  work="$RELEASE.work"
  rm -rf -- "${RELEASE:?}" "${work:?}"
  mkdir -p "$RELEASE" "$work"
  git clone -q --no-hardlinks "$REPO" "$work/repo"
  git -C "$work/repo" checkout -q --detach "$commit"
  served="$RELEASE/served"
  for version in "$VERSION" "$NEWER" "$BROKEN" "$BROKEN_TOO"; do
    if [ "$version" = "$BROKEN" ]; then break_manager "$work/repo"; fi
    git -C "$work/repo" tag -l "v$version" | xargs -r git -C "$work/repo" tag -d >/dev/null
    commit_version "$work/repo" "$version"
    npm_config_cache="$STORE/npm" UV_CACHE_DIR="$STORE/uv" "$work/repo/scripts/build-release.sh" "$version" >"$RELEASE/build-$version.log" 2>&1 ||
      die "the release $version could not be built: $RELEASE/build-$version.log"
    mkdir -p "$served/v$version"
    cp -- "$work/repo/dist-release/eyeball-$version-py3-none-any.whl" "$work/repo/dist-release/constraints.txt" \
      "$work/repo/dist-release/SHA256SUMS" "$work/repo/scripts/install.sh" "$served/v$version/"
  done
  # As a person had it before there were releases: the source, with the page built into it.
  mkdir "$work/old"
  git -C "$REPO" archive --prefix="eyeball-$OLD/" "v$OLD" | tar -x -C "$work/old"
  (cd "$work/old/eyeball-$OLD/web" && npm_config_cache="$STORE/npm" npm ci --include=dev && npm run build) \
    >"$RELEASE/build-$OLD.log" 2>&1 || die "the page of $OLD could not be built: $RELEASE/build-$OLD.log"
  tar -C "$work/old" --exclude=node_modules --exclude=mobile -cf "$RELEASE/old.tar" "eyeball-$OLD"
  make_certificate
  rm -rf -- "${work:?}"
  touch "$RELEASE/done"
}

# An authority of its own, which the machine is told to trust, and a certificate from it for the addresses that
# the machine serves to itself. Not one certificate for both: uv refuses that.
make_certificate() {
  (
    cd "$RELEASE"
    openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=Eyeball vm-test" -keyout ca.key -out ca.pem
    openssl req -newkey rsa:2048 -nodes -subj "/CN=github.com" -keyout key.pem -out request.pem
    openssl x509 -req -in request.pem -CA ca.pem -CAkey ca.key -CAcreateserial -days 30 -out cert.pem \
      -extfile <(printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n' "$(printf 'DNS:%s,' "${SERVED[@]}" | sed 's/,$//')")
  ) >"$RELEASE/certificate.log" 2>&1 || die "the certificate could not be made: $RELEASE/certificate.log"
}

# --- the machine ---

# When a process started, which tells it from a later one with its number.
start_of() { sed 's/.*) //' "/proc/$1/stat" 2>/dev/null | cut -d' ' -f20; }

# Whether the machine that is noted in a place still runs, as one that was kept.
is_taken() {
  local process="" start=""
  read -r process start <"$1" || true
  [ -n "$start" ] && [ "$(start_of "$process")" = "$start" ]
}

# Takes one of two places, with a lock while this script runs and a note about the machine for as long as that runs.
take_a_place() {
  local place free
  for place in 1 2; do
    PLACE="$STORE/place.$place"
    exec 7>>"$PLACE"
    if flock -n 7 && ! is_taken "$PLACE"; then break; fi
    exec 7>&-
    [ "$place" = 1 ] || die "two machines of this script are running already"
  done
  free="$(awk '$1 == "MemAvailable:" { print int($2 / 1024) }' /proc/meminfo)"
  [ "$free" -ge "$NEEDED_MEMORY_MB" ] || die "only $free MB of memory are available, and this wants $NEEDED_MEMORY_MB"
  free="$(df -Pk "$STORE" | awk 'NR == 2 { print int($4 / 1024 / 1024) }')"
  [ "$free" -ge "$NEEDED_DISK_GB" ] || die "only $free GB are free in $STORE, and this wants $NEEDED_DISK_GB"
}

free_port() { python3 -I -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }

write_seed() {
  local password="$RUN/password" # of this machine only
  openssl rand -hex 12 >"$password"
  ssh-keygen -q -t ed25519 -N "" -C vm-test -f "$RUN/key"
  cat >"$RUN/user-data" <<EOF
#cloud-config
hostname: clean
disable_root: false
ssh_pwauth: false
users:
  - name: root
    ssh_authorized_keys: ["$(cat "$RUN/key.pub")"]
  - name: tester
    groups: [sudo]
    shell: /bin/bash
    lock_passwd: false
    passwd: "$(openssl passwd -6 -in "$password")"
    ssh_authorized_keys: ["$(cat "$RUN/key.pub")"]
EOF
  cloud-localds "$RUN/seed.iso" "$RUN/user-data"
}

# QEMU's user network hands the machine's connections to the network namespace it runs in. There,
# loopback is empty, and the filter drops what goes to private, link-local and Tailscale addresses, such
# as this computer's own. Name lookups go to 10.77.0.1, where pasta passes them on.
IN_NAMESPACE='
set -euo pipefail
nft -f - <<RULES
table inet fence {
  chain out {
    type filter hook output priority 0; policy accept;
    oifname "lo" accept
    ip daddr 10.77.0.1 udp dport 53 accept
    ip daddr 10.77.0.1 tcp dport 53 accept
    ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16, 224.0.0.0/3 } counter reject
    meta nfproto ipv6 counter reject
  }
}
RULES
mount --bind "$RUN/resolv.conf" "$(readlink -f /etc/resolv.conf)"
exec qemu-system-x86_64 -name eyeball-vm-test -enable-kvm -cpu host -smp "$PROCESSORS" -m "$MEMORY_MB" \
  -drive "file=$RUN/disk.qcow2,if=virtio,discard=unmap" -drive "file=$RUN/seed.iso,if=virtio,format=raw,readonly=on" \
  -netdev "user,id=net,ipv6=off,hostfwd=tcp:127.0.0.1:$PORT-:22" -device virtio-net-pci,netdev=net \
  -device virtio-rng-pci -display none -monitor none -serial "file:$RUN/serial.log"
'

start_machine() {
  local dns
  qemu-img create -q -f qcow2 -F qcow2 -b "$BASE" "$RUN/disk.qcow2" "$DISK"
  write_seed
  printf 'nameserver 10.77.0.1\n' >"$RUN/resolv.conf"
  dns="$(awk '$1 == "nameserver" && $2 ~ /^[0-9.]+$/ { print $2; exit }' /etc/resolv.conf)"
  [ -n "$dns" ] || die "this computer has no IPv4 name server in /etc/resolv.conf"
  PORT="$(free_port)"
  export RUN PORT PROCESSORS MEMORY_MB
  # Its own process group, so that cleaning up ends pasta and QEMU together and nothing else.
  setsid pasta --foreground --quiet --ipv4-only --config-net --no-map-gw --host-lo-to-ns-lo \
    --address 10.77.0.2 --netmask 24 --gateway 10.77.0.1 --dns-forward 10.77.0.1 --dns-host "$dns" \
    --tcp-ports "127.0.0.1/$PORT" --udp-ports none --tcp-ns none --udp-ns none \
    -- bash -c "$IN_NAMESPACE" >"$RUN/machine.log" 2>&1 </dev/null &
  MACHINE=$!
  printf '%s %s\n' "$MACHINE" "$(start_of "$MACHINE")" >"$PLACE"
  say "Machine started: process $MACHINE, SSH on 127.0.0.1:$PORT"
}

ssh_options() {
  printf '%s\n' -i "$RUN/key" -o IdentitiesOnly=yes -o IdentityAgent=none -o StrictHostKeyChecking=accept-new \
    -o "UserKnownHostsFile=$RUN/known_hosts" -o LogLevel=ERROR -o ConnectTimeout=5 -o ServerAliveInterval=15
}

as_root() { ssh -F none "${OPTIONS[@]}" -p "$PORT" -o BatchMode=yes root@127.0.0.1 "$@"; }

wait_for_machine() {
  local tries
  mapfile -t OPTIONS < <(ssh_options)
  for ((tries = 0; tries < 90; tries++)); do
    kill -0 "$MACHINE" 2>/dev/null || die "the machine stopped: $RUN/machine.log"
    if as_root true </dev/null 2>/dev/null; then
      as_root 'cloud-init status --wait' </dev/null >"$RUN/cloud-init.txt" 2>&1 || true # 2 = done, with warnings
      grep -q 'status: done' "$RUN/cloud-init.txt" || die "cloud-init failed: $RUN/cloud-init.txt"
      return 0
    fi
    sleep 2
  done
  die "the machine did not answer: $RUN/serial.log"
}

# Stops the run when the machine can reach a service of this computer, by any of its addresses. It tries
# ports that something here listens on now, as any other would prove nothing.
check_fence() {
  local ports
  # Without this machine's own SSH, which QEMU listens for on this side of the fence.
  ports="$(ss -Hltn | awk -v own="$PORT" '{ sub(/.*:/, "", $4); if ($4 != own && $4 < 32768) print $4 }' | sort -un | tail -n 8 | xargs)"
  [ -n "$ports" ] || die "nothing listens on this computer, so there is nothing to try the fence with"
  as_root bash -s >"$RUN/fence.txt" <<EOF
for address in 10.0.2.2 $(hostname -I | tr ' ' '\n' | grep -v : | xargs); do
  for port in $ports; do
    if timeout 5 bash -c "exec 3<>/dev/tcp/\$address/\$port" 2>/dev/null; then echo "\$address:\$port ANSWERS"
    else echo "\$address:\$port not reachable"; fi &
  done
done
wait
EOF
  [ "$(grep -c 'not reachable' "$RUN/fence.txt")" -ge 2 ] && ! grep -q ANSWERS "$RUN/fence.txt" ||
    die "the machine reaches a service of this computer: $RUN/fence.txt"
  as_root 'python3 -c "import urllib.request as u; u.urlopen(\"https://pypi.org/\")"' </dev/null ||
    die "the machine does not reach the internet"
  say "The machine reaches the internet, but none of this computer's addresses ($RUN/fence.txt)"
}

# The machine serves the releases to itself, under the real addresses, so that the unchanged command and script
# are what is tried. Anything else is fetched from the real ones. What uv downloaded in earlier runs comes along,
# for a slow line: uv asks for it as ever, and compares it with its checksums.
give_releases() {
  tar -C "$RELEASE" -c served old.tar cert.pem key.pem ca.pem | as_root 'mkdir -p /srv/release && tar -x --no-same-owner -C /srv/release'
  as_root 'cat >/srv/release/serve.py' <"$HERE/vm_test_server.py"
  mkdir -p "$STORE/downloads"
  tar -C "$STORE/downloads" -c . | as_root 'mkdir -p /srv/release/kept && tar -x --no-same-owner -C /srv/release/kept'
  as_root bash -s -- "${SERVED[@]}" <<'EOF'
set -euo pipefail
cd /srv/release
python3 - "$@" >addresses <<'PY'
import json, socket, sys
def look_up(name):
    try:
        return socket.getaddrinfo(name, 443, socket.AF_INET)[0][4][0]
    except OSError:
        return ""  # antoniobruchi.dev is never asked
print(json.dumps({name: look_up(name) for name in sys.argv[1:]}))
PY
echo "127.0.0.1 $*" >>/etc/hosts
cp ca.pem /usr/local/share/ca-certificates/vm-test.crt
update-ca-certificates >/dev/null 2>&1
# uv trusts only the authorities that it brings along, unless it is told to ask the system.
mkdir -p /etc/uv
echo 'system-certs = true' >/etc/uv/uv.toml
chmod 600 key.pem
cat >/etc/systemd/system/vm-test-release.service <<'UNIT'
[Unit]
After=network-online.target
Wants=network-online.target
[Service]
ExecStart=/usr/bin/python3 /srv/release/serve.py
[Install]
WantedBy=multi-user.target
UNIT
systemctl enable -q --now vm-test-release
EOF
}

take_downloads() {
  local new
  new="$(mktemp -d "$STORE/tmp/downloads.XXXXXX")"
  if as_root 'cd /srv/release/kept && find . -type f -name "[0-9a-f]*" -print0 | tar --null -T - -c' </dev/null | tar -x --no-same-owner -C "$new"; then
    find "$new" -maxdepth 1 -type f -exec mv -n -t "$STORE/downloads" {} +
  fi
  rm -rf -- "${new:?}"
}

clean_up() {
  local status=$?
  trap - EXIT
  trap '' INT TERM HUP
  if [ -n "${MACHINE:-}" ]; then
    if [ "$KEEP" = yes ] && kill -0 "$MACHINE" 2>/dev/null; then
      say "The machine is still running. To enter it (root also works; tester's password is in $RUN/password):"
      printf '  ssh -F none -i %s -o UserKnownHostsFile=%s -p %s tester@127.0.0.1\n' "$RUN/key" "$RUN/known_hosts" "$PORT"
      say "To stop it: kill -- -$MACHINE. Then delete its disk, seed.iso, key and password in $RUN"
      exit "$status"
    fi
    kill -- "-$MACHINE" 2>/dev/null || true
    wait "$MACHINE" 2>/dev/null || true
  fi
  if [ -n "${RUN:-}" ]; then
    rm -f -- "${RUN:?}"/{disk.qcow2,seed.iso,user-data,key,key.pub,known_hosts,password,resolv.conf,ssh_options}
    say "The machine is gone. Results: $RUN"
  fi
  exit "$status"
}

main() {
  KEEP=no
  local only_releases=no tool image="" status=0
  while :; do
    case "${1:-}" in
      --keep) KEEP=yes; shift ;;
      --make-releases) only_releases=yes; shift ;;
      -*) usage >&2; exit 2 ;;
      *) break ;;
    esac
  done
  mkdir -p "$STORE"/{images,release,runs,tmp}
  export TMPDIR="$STORE/tmp"
  if [ "$only_releases" = yes ]; then
    exec 8>"$STORE/lock"
    flock 8
    make_releases
    return 0
  fi
  if [ $# -lt 2 ]; then usage >&2; exit 2; fi
  image="$1"
  shift
  for tool in qemu-system-x86_64 qemu-img cloud-localds pasta nft openssl; do
    command -v "$tool" >/dev/null || die "$tool is missing; see the top of this script"
  done
  python3 -I "$HERE/vm_test_driver.py" --check "$@" || exit 2

  exec 8>"$STORE/lock" # two runs at once make the image and the releases once
  flock 8
  get_image "$image"
  make_releases
  take_a_place
  exec 8>&-

  RUN="$(mktemp -d "$STORE/runs/$(date +%m%d-%H%M%S)-$image-$1.XXXX")"
  trap clean_up EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM HUP
  git -C "$REPO" rev-parse HEAD >"$RUN/commit.txt"
  start_machine
  wait_for_machine
  check_fence
  give_releases
  ssh_options >"$RUN/ssh_options"
  python3 -I "$HERE/vm_test_driver.py" "$@" --image "$image" --run "$RUN" --port "$PORT" || status=$?
  take_downloads || true
  return "$status"
}

main "$@"; exit # read as one line: the file may change while this runs
