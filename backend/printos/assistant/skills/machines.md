---
name: machines
title: Machines, connexion et pilotage
description: état et capacités des imprimantes, connexion (SDCP, OctoPrint, Moonraker/Klipper, Bambu), commandes pause/reprise/arrêt, caméra, calibration
keywords: prusalink, usb, série, serie, serial, imprimante, imprimantes, printer, printers, impresora, machine, machines, état, etat, status, statut, en cours, printing, progression, progress, combien reste, temps restant, remaining, connexion, connecter, connect, connection, conectar, réseau, reseau, network, wifi, wi-fi, ip, adresse ip, sdcp, octoprint, moonraker, klipper, mainsail, fluidd, marlin, bambu, lan mode, mode lan, api, clé api, api key, pause, mettre en pause, reprendre, resume, arrêter, arreter, stop, annuler, cancel, caméra, camera, webcam, flux, stream, firmware, calibrer, calibration, calibrate, nivellement, leveling, bed mesh, pid, z offset, température en direct, live temperature, ajouter une imprimante, add printer
related: diagnostic, entretien
---
# Compétence : machines

## Lire l'état
- `list_printers` : toutes les machines et leur état en direct ; `get_printer` : fiche (type, volume, capacités,
  connexion), état en direct (progression, couche, températures si la machine les publie), événements récents,
  profils liés.
- Ne donner que ce que la machine publie : une valeur absente de l'état n'existe pas (ne pas l'estimer). Temps
  restant : celui de la machine, ou un calcul explicite à partir de la progression en le disant.

## Piloter
`printer_command` : `pause`, `resume`, `stop`, `camera_on`, `camera_off`, seulement si la machine le supporte et que
l'utilisateur le demande ou l'accepte (carte de confirmation). `stop` est irréversible pour l'impression en cours :
le rappeler. Ne pas proposer d'arrêter sur un simple doute visuel : proposer d'abord `pause`.
L'envoi d'un fichier et le lancement d'une impression se font dans l'interface (ou par le lancement automatique réglé
par l'utilisateur dans Plan) : l'assistant ne les fait pas.

## Connexion (vérifications par protocole)
| Protocole | À vérifier |
|---|---|
| SDCP (Elegoo Saturn, Mars, Centauri…) | même sous-réseau, IP fixe ou bail DHCP réservé, Wi-Fi actif, découverte UDP 3000 et WebSocket 3030 autorisés par le pare-feu, firmware compatible SDCP |
| OctoPrint | URL complète (http://ip:port), clé API (Réglages › API d'OctoPrint), service démarré, imprimante connectée côté OctoPrint |
| Moonraker / Klipper | URL et port (7125 par défaut), `trusted_clients` ou clé API, Klipper « ready » (pas « shutdown ») |
| Bambu Lab (X1, P1, A1) | IP, numéro de série, code d'accès LAN affiché sur la machine ; port 8883 (MQTT TLS) ; selon le firmware, « LAN only » et « Developer mode » requis pour piloter (la lecture d'état fonctionne en général sans) ; envoi de fichier et caméra non gérés |
| PrusaLink (MK4, XL, MINI, Core One…) | IP, utilisateur « maker » et mot de passe affichés sur la machine (authentification digest) |
| USB / série (Marlin) | port série et vitesse (souvent 115200 ou 250000), aucune autre application (trancheur, OctoPrint) sur le port ; PRINT OS lance les fichiers déjà sur la carte SD, sans streaming depuis le PC |
| Caméra | flux RTSP/MJPEG ou caméra de la machine ; ffmpeg disponible pour l'enregistrement |
Toujours : la machine répond-elle au ping ? Un VPN ou un réseau invité (isolation des clients) bloque souvent la découverte.

## Calibration (où elle se fait)
- Klipper : `printer.cfg` et macros (PROBE_CALIBRATE, BED_MESH_CALIBRATE, SHAPER_CALIBRATE, PID_CALIBRATE) — sur
  l'interface Klipper, pas dans PRINT OS.
- Marlin : G-code et EEPROM (M851 Z-offset, G29, M303 PID, M500 sauvegarde) — via un terminal série ou OctoPrint.
- Résine : nivellement du plateau selon la notice, test d'exposition (compétence `resine`).
Donner la procédure générale et renvoyer à la documentation du firmware ; ne jamais inventer une commande.

## Mémoire
Proposer `remember` pour une particularité de machine confirmée (IP, réglage validé, comportement observé).
