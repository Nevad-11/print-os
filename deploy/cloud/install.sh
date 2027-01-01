#!/bin/bash
# Installs PRINT OS Cloud and its public site on a new server (Debian 12+ or Ubuntu 22.04+), from a copy of the repository:
#   sudo apt-get update && sudo apt-get install -y git && sudo git clone https://github.com/Nevad-11/print-os /opt/printos
#   sudo /opt/printos/deploy/cloud/install.sh example.org        the site at example.org, the service at app.example.org
# Can be run again: what is done is kept. It changes the firewall, the automatic updates and the SSH settings of this server: for a server
# that does nothing else. The messages are in French, for whoever installs it.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
say() { printf '\n== %s\n' "$*"; }
stop() { printf '\nArrêt : %s\n' "$*" >&2; exit 1; }

site=${1:-}
[ "$(id -u)" = 0 ] || stop "lancez cette commande avec sudo."
[[ "$site" =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]] || stop "donnez le nom de domaine, sans www ni https : install.sh votre-domaine.fr"
. /etc/os-release
case "$ID" in debian|ubuntu) ;; *) stop "prévu pour Debian ou Ubuntu, pas pour $ID.";; esac
memory=$(awk '/MemTotal/ { print int($2 / 1024) }' /proc/meminfo)
[ "$memory" -ge 3500 ] || stop "il faut au moins 4 Go de mémoire (ici : $memory Mo)."
if [ -e .env ] && ! grep -qx "SITE_DOMAIN=$site" .env; then stop "ce serveur est déjà réglé pour un autre nom (deploy/cloud/.env)."; fi

say "Mises à jour du système, et chaque nuit celles de sécurité"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get upgrade -yq
apt-get install -yq ca-certificates curl git ufw iptables unattended-upgrades
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

say "Docker"
if ! docker compose version >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$ID $VERSION_CODENAME stable" > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -yq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

say "Pare-feu : seuls SSH et le web entrent"
ports=$(sshd -T 2>/dev/null | awk '$1 == "port" { print $2 }' || true)
for p in ${ports:-22}; do ufw allow "$p/tcp" >/dev/null; done      # first of all: the door this is typed through
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw allow 443/udp >/dev/null
ufw default deny incoming >/dev/null
ufw --force enable
install -m 0755 outgoing.sh /usr/local/sbin/printos-outgoing
cat > /etc/systemd/system/printos-outgoing.service <<'EOF'
[Unit]
Description=Keeps the containers of PRINT OS Cloud away from private networks
After=docker.service
Requires=docker.service
PartOf=docker.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/printos-outgoing
[Install]
WantedBy=docker.service
EOF
systemctl daemon-reload
systemctl enable -q printos-outgoing
systemctl restart printos-outgoing

say "Connexion au serveur"
person=${SUDO_USER:-root}
if [ -s "$(getent passwd "$person" | cut -d: -f6)/.ssh/authorized_keys" ]; then
  echo "PasswordAuthentication no" > /etc/ssh/sshd_config.d/00-printos.conf
  if sshd -t; then systemctl reload ssh; echo "par clé seulement : les mots de passe sont refusés"; else rm /etc/ssh/sshd_config.d/00-printos.conf; fi
else
  echo "ATTENTION : $person se connecte par mot de passe. Ajoutez une clé SSH puis relancez cette commande."
fi

say "Fabrication du programme (quelques minutes)"
docker compose -f setup.yaml build -q setup

say "Réglages"
[ -e .env ] || docker compose -f setup.yaml run --rm setup --domain "app.$site" --site "$site"
if [ -t 0 ]; then docker compose -f setup.yaml run --rm ask; else echo "pas de clavier ici : lancez ensuite  docker compose -f setup.yaml run --rm ask"; fi
for name in PRINTOS_CLOUD_SMTP_HOST PRINTOS_CLOUD_MAIL_FROM; do
  grep -q "^$name=." .env || stop "$name est vide : le service ne démarre pas sans e-mails. Relancez cette commande quand vous aurez la réponse."
done

say "Démarrage"
docker compose up --build -d
if grep -q '^RESTIC_REPOSITORY=[^/]' .env; then
  docker compose run --rm backup sh -c 'restic cat config >/dev/null 2>&1 || restic init' || echo "ATTENTION : l'emplacement des sauvegardes refuse. Vérifiez RESTIC_REPOSITORY et sa clé dans .env."
else
  echo "ATTENTION : aucune sauvegarde hors de ce serveur (RESTIC_REPOSITORY)."
fi
echo "Gardez hors de ce serveur, dans un gestionnaire de mots de passe : RESTIC_PASSWORD et PRINTOS_CLOUD_SECRET_KEY (fichier $PWD/.env)."

say "Contrôle"
sleep 20                                            # the time to get the certificates
./check.sh || true
echo
echo "Pour ouvrir un premier compte :  cd $PWD && docker compose run --rm migrate python -m printos_cloud invite votre@adresse"
