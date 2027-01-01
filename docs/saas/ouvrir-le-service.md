# Ouvrir le service : ce qu'il faut fournir, et dans quel ordre

Le programme, le site public et l'installation du serveur sont prêts. Il manque ce que personne ne peut faire à la place de l'exploitant : des comptes, un nom, des réponses. **Aucun mot de passe ni aucune clé ne se donne dans une conversation ou dans ce dépôt** : ils se tapent sur le serveur, où ils restent.

L'exploitant est la personne (majeure, ou l'entreprise) au nom de qui les comptes sont ouverts et qui accepte les textes légaux.

## 1. Décider

- [ ] **Le nom.** PRINTOS est une marque déposée par HP aux États-Unis, pour l'impression : mieux vaut en choisir un autre avant d'acheter le domaine. Vérifier qu'il est libre sur [data.inpi.fr](https://data.inpi.fr) et [TMview](https://www.tmdn.org/tmview/).
- [ ] **Essai gratuit ou vente.** L'essai gratuit ne demande pas d'entreprise. Vendre en demande une, ainsi qu'un avis d'avocat sur les textes et de comptable sur la TVA.

## 2. Ouvrir les comptes

Environ 16 € TTC par mois en tout (relevé du 30 décembre 2026, à revérifier au moment d'acheter).

| Quoi | Où | À retenir |
|---|---|---|
| Nom de domaine en .fr | OVHcloud | |
| Serveur : VPS-2, 4 cœurs, 8 Go, en France, **Debian 13 ou Ubuntu 24.04** | OVHcloud | donner une **clé SSH** à la commande plutôt qu'un mot de passe |
| Boîte de contact, `contact@le-domaine` | OVHcloud | c'est l'adresse publique |
| Envoi des e-mails : Transactional Email | Scaleway | ajouter le domaine, noter l'identifiant SMTP, créer une clé d'API |
| Sauvegardes : un Object Storage **privé**, à Paris | Scaleway, même compte | créer une clé d'API à part, limitée à ce stockage |
| Surveillance extérieure (facultatif) | au choix | lui donner `https://app.le-domaine/api/health` |

Activer la double authentification sur les deux comptes : qui les tient, tient le service.

## 3. Régler le domaine

Chez OVHcloud, dans la zone DNS, avec l'adresse IPv4 du serveur :

| Nom | Type | Valeur |
|---|---|---|
| (vide) | A | l'adresse du serveur |
| `www` | A | l'adresse du serveur |
| `app` | A | l'adresse du serveur |
| (vide) | TXT | **un seul** SPF, qui contient OVHcloud et Scaleway : `v=spf1 include:mx.ovh.com include:_spf.tem.scaleway.com -all` |
| donné par Scaleway | TXT | DKIM, à recopier |
| `_dmarc` | TXT | `v=DMARC1; p=none; rua=mailto:contact@le-domaine`, puis `p=quarantine` quand tout arrive bien |

Supprimer les enregistrements A et AAAA qu'OVHcloud a mis d'avance sur ces trois noms. Garder les MX de la boîte de contact. Puis demander à Scaleway de vérifier le domaine.

## 4. Installer

Sur le serveur :

```bash
sudo apt-get update && sudo apt-get install -y git && sudo git clone https://github.com/Nevad-11/print-os /opt/printos
```

```bash
sudo /opt/printos/deploy/cloud/install.sh le-domaine.fr
```

La commande pose ces questions ; une réponse vide laisse la question pour plus tard.

- Envoi des e-mails : serveur `smtp.tem.scaleway.com`, identifiant, mot de passe (la clé secrète), adresse qui envoie, par exemple `service@le-domaine.fr`.
- Adresse à prévenir en cas de problème.
- Sauvegardes : `s3:https://s3.fr-par.scw.cloud/nom-du-stockage`, identifiant et secret de sa clé.
- Pour les textes légaux, **publics** : nom de l'exploitant, responsable de la publication, adresse de contact ; nom, adresse, téléphone et pays de l'hébergeur ; qui garde les sauvegardes et envoie les e-mails, et dans quel pays.
- L'exploitant a-t-il lu les quatre textes de [docs/legal](../legal) ?

Si une entreprise existe : mettre `professionnel = true` dans `deploy/cloud/operator.toml`, puis relancer l'installation, qui demande le reste (forme, adresse, téléphone, SIREN, tribunal).

Si le nom change : `PRINTOS_CLOUD_BRAND` dans `deploy/cloud/.env`.

## 5. Mettre à l'abri

Dans un gestionnaire de mots de passe, **hors du serveur** : `RESTIC_PASSWORD` et `PRINTOS_CLOUD_SECRET_KEY`, qui sont dans `deploy/cloud/.env`. Sans le premier, aucune sauvegarde ne peut être relue, par personne.

## 6. Vérifier avant d'inviter

- [ ] `sudo ./check.sh --mail une@adresse` ne signale aucun problème, et le message arrive ailleurs que dans les indésirables (essayer Gmail et Outlook).
- [ ] Un premier compte ouvert par `invite`, avec la double authentification.
- [ ] Un Bridge relié à une vraie imprimante, une impression lancée depuis le navigateur, **quelqu'un à côté de la machine**.
- [ ] Une sauvegarde restaurée ailleurs ([comment](operations.md#restoring)).
- [ ] Trois à cinq ateliers pendant un mois, avant de parler de prix.

## 7. Plus tard, pour vendre

- [ ] Entreprise créée, avis d'avocat et de comptable, prix décidés dans `operator.toml` et dans Stripe.
- [ ] Compte Stripe vérifié au nom de l'entreprise, l'abonnement essayé d'abord en mode test, sur le serveur ([comment](billing.md)).
- [ ] Paiement réel activé par une décision explicite : il est refusé tant que `PRINTOS_CLOUD_STRIPE_LIVE` n'est pas réglé.
